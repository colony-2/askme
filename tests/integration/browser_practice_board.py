"""Exercise the installed board in its production bundle and the real practice demo."""

import argparse
import json
import os
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright


@contextmanager
def serve_dist(dist):
    with ThreadingHTTPServer(('127.0.0.1', 0), partial(SimpleHTTPRequestHandler, directory=dist)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join()


BOARD = '.ask-practice-board'
HANDLE = '.ask-practice-board__handle'
TITLE = '.ask-practice-board__title'
HINT = '.ask-practice-board__hint'
DIRECTIONS = {'left': (-80, 0), 'right': (80, 0), 'up': (0, -80), 'down': (0, 80)}


def target(board, direction):
    return board.locator(f'[data-direction="{direction}"]')


def patch(page, **props):
    page.evaluate('props => window.fixture.set(props)', props)


def events(page):
    return page.evaluate('window.fixture.events')


def middle(locator):
    box = locator.bounding_box()
    return (box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)


class Drag:
    def __init__(self, page, board, touch=False):
        self.page = page
        handle = board.locator(HANDLE)
        handle.scroll_into_view_if_needed()
        self.start_x, self.start_y = middle(handle)
        self.cdp = page.context.new_cdp_session(page) if touch else None
        if self.cdp:
            self.touch('touchStart', [{'x': self.start_x, 'y': self.start_y, 'id': 0}])
        else:
            page.mouse.move(self.start_x, self.start_y)
            page.mouse.down()

    def touch(self, kind, points):
        self.cdp.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': points})

    def move(self, delta):
        dx, dy = delta
        if self.cdp:
            self.touch('touchMove', [{'x': self.start_x + dx, 'y': self.start_y + dy, 'id': 0}])
        else:
            self.page.mouse.move(self.start_x + dx, self.start_y + dy)

    def release(self, cancel=False):
        if self.cdp:
            self.touch('touchCancel' if cancel else 'touchEnd', [])
            self.cdp.detach()
        else:
            assert not cancel
            self.page.mouse.up()


def preview(board, direction):
    highlighted = board.locator('.is-highlighted')
    expect(highlighted).to_have_count(1)
    expect(highlighted).to_have_attribute('data-direction', direction)
    expect(board.locator(HINT)).to_contain_text('Release: ')
    assert highlighted.evaluate('el => getComputedStyle(el).backgroundColor') == 'rgb(237, 241, 255)'
    for other in board.locator('button[data-direction]:not(.is-highlighted)').all():
        assert other.evaluate('el => getComputedStyle(el).backgroundColor') == 'rgb(255, 255, 255)'


def clear(board):
    expect(board.locator('.is-highlighted, .is-ready, .is-dragging')).to_have_count(0)
    assert board.locator(HANDLE).evaluate('element => element.style.transform') == ''
    expect(board.locator(HINT)).to_have_text('Tap an answer, use arrow keys, or drag toward it')


def geometry(page, board, directions):
    card = board.bounding_box()
    handle = board.locator(HANDLE)
    handlesize = handle.bounding_box()
    cx, cy = middle(handle)
    found = {'width': card['width'], 'handle': [handlesize['width'], handlesize['height']]}
    for direction in directions:
        control = target(board, direction)
        center_x, center_y = middle(control)
        box = control.bounding_box()
        assert {'left': center_x < cx and abs(center_y - cy) < 2, 'right': center_x > cx and abs(center_y - cy) < 2,
                'up': center_y < cy and abs(center_x - cx) < 2, 'down': center_y > cy and abs(center_x - cx) < 2}[direction]
        assert card['x'] < box['x'] and box['x'] + box['width'] < card['x'] + card['width']
        assert control.evaluate('button => button.scrollWidth <= button.clientWidth')
        found[direction] = [round(center_x - cx, 2), round(center_y - cy, 2), round(box['width'], 2), round(box['height'], 2)]
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    return found


def start_demo(page, base):
    page.goto(base)
    page.locator('#start-button').click()
    expect(page.locator(BOARD).locator(TITLE)).to_have_text(
        'When you archive a cell, what should happen to its jobs?', timeout=15000)


def parity(browser, host, demo, evidence):
    results = {}
    for width in (1280, 390, 320):
        settings = dict(viewport={'width': width, 'height': 900}, device_scale_factor=1)
        if width != 1280:
            settings.update(is_mobile=True, has_touch=True)
        standalone = browser.new_page(**settings)
        embed = browser.new_page(**settings)
        start_demo(standalone, demo)
        embed.goto(host)
        actual, packed = standalone.locator(BOARD), embed.locator('#primary').locator(BOARD)
        expect(packed.locator(TITLE)).to_be_visible()
        initial = geometry(standalone, actual, DIRECTIONS)
        prompt = actual.locator(TITLE).inner_text()
        choices = [{'id': target(actual, direction).get_attribute('data-option'),
                    'label': target(actual, direction).locator('.ask-practice-board__label').inner_text()}
                   for direction in ('left', 'right', 'up')]
        lower = target(actual, 'down').locator('.ask-practice-board__label').inner_text()
        patch(embed, prompt=prompt, choices=choices, width=initial['width'], selectedOptionId=None,
              action={'id': 'lower', 'label': lower})
        expect(packed.locator(TITLE)).to_have_text(prompt)
        match = geometry(embed, packed, DIRECTIONS)
        assert match == initial, (width, initial, match)
        results[str(width)] = match
        size = {1280: 'desktop', 390: 'mobile', 320: 'mobile-320'}[width]
        for page, board, mode in ((standalone, actual, 'standalone'), (embed, packed, 'packed')):
            board.evaluate("element => element.scrollIntoView({block: 'center'})")
            drag = Drag(page, board, touch=(width != 1280))
            drag.move(DIRECTIONS['left'])
            preview(board, 'left')
            board.screenshot(path=evidence / f'board-{size}-{mode}.png', animations='disabled')
            drag.move((0, 0))
            drag.release()
            clear(board)
        if width == 1280:
            long = 'Keep scheduled jobs running in the background ' * 3
            patch(embed, width=320, choices=[{'id': 'long', 'label': long},
                                             {'id': 'right', 'label': 'ContinuousBackgroundWork' * 3}], action=None)
            expect(target(packed, 'up')).to_have_count(0)
            expect(target(packed, 'down')).to_have_count(0)
            results['narrow desktop'] = geometry(embed, packed, ('left', 'right'))
            assert results['narrow desktop']['handle'][0] == 64
            label = target(packed, 'left').locator('.ask-practice-board__label')
            assert label.bounding_box()['height'] > 3 * 18
        standalone.close()
        embed.close()
    (evidence / 'board-geometry.json').write_text(json.dumps(results, indent=2) + '\n')
    print('Parity: identical board geometry at 1280, 390 and 320; narrow-column wrapping passed.', flush=True)


def key(page, key_name, **modifiers):
    return page.evaluate('''init => !document.activeElement.dispatchEvent(
      new KeyboardEvent('keydown', {...init, bubbles:true, cancelable:true}))''', {'key': key_name, **modifiers})


def interaction(browser, host, touch):
    page = browser.new_page(viewport={'width': 390 if touch else 1000, 'height': 900},
                            is_mobile=touch, has_touch=touch)
    requests, errors = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(host, wait_until='networkidle')
    page.on('request', lambda request: requests.append(request.url))
    original_url = page.url
    board = page.locator('#primary').locator(BOARD)
    handle, title = board.locator(HANDLE), board.locator(TITLE)
    ids = {'left': 'keep', 'right': 'stop', 'up': 'ask', 'down': 'other'}
    expect(title).to_have_text('How should archived cells behave?')

    def check_activation(before, direction, method):
        down = direction == 'down'
        page.wait_for_function('count => fixture.events.length > count', arg=before, timeout=3000)
        actual = events(page)[before:]
        assert actual == [dict(
            kind='action' if down else 'select', questionId='q1', presentationKey='show1', method=method,
            **{('actionId' if down else 'optionId'): ids[direction]})], (direction, method, actual)
        expect(title).to_have_text('How should archived cells behave?')
        expect(board.locator('[aria-pressed=true]')).to_have_attribute('data-option', 'stop')

    for direction in ('left', 'down'):
        before = len(events(page))
        control = target(board, direction)
        control.tap() if touch else control.click()
        check_activation(before, direction, 'tap')

    for direction, delta in DIRECTIONS.items():
        before = len(events(page))
        drag = Drag(page, board, touch)
        if direction == 'left':
            drag.move(DIRECTIONS['right'])
            preview(board, 'right')
            assert len(events(page)) == before
        drag.move(delta)
        preview(board, direction)
        assert len(events(page)) == before
        expect(page.locator('#outside')).not_to_have_class('is-highlighted')
        assert target(board, 'right').evaluate('el => getComputedStyle(el).boxShadow') != 'none'
        drag.release()
        clear(board)
        check_activation(before, direction, 'swipe')

    handle.focus()
    for direction in DIRECTIONS:
        before = len(events(page))
        page.keyboard.press('Arrow' + direction.title())
        check_activation(before, direction, 'keyboard')
    page.keyboard.press('Tab')
    page.keyboard.press('Shift+Tab')
    assert handle.evaluate('el => getComputedStyle(el).outlineStyle') == 'solid'
    for button_key in ('Enter', 'Space'):
        before = len(events(page))
        target(board, 'up').press(button_key)
        check_activation(before, 'up', 'keyboard')

    before = len(events(page))
    page.evaluate('''() => {
      document.activeElement.blur();
      window.bodyArrow = null;
      document.body.addEventListener('keydown', event => { window.bodyArrow = event.defaultPrevented; }, {once:true});
    }''')
    assert page.evaluate('document.activeElement === document.body')
    page.keyboard.press('ArrowLeft')
    assert page.evaluate('bodyArrow === false')
    page.locator('#outside').focus()
    page.keyboard.press('ArrowLeft')
    assert not key(page, 'ArrowLeft')
    assert page.locator('#outside').evaluate("element => getComputedStyle(element).display !== 'flex'")
    handle.focus()
    for modifier in ('shiftKey', 'altKey', 'ctrlKey', 'metaKey'):
        assert not key(page, 'ArrowLeft', **{modifier: True}), modifier
        assert len(events(page)) == before, modifier
    assert not key(page, 'ArrowLeft', repeat=True)
    choices = page.evaluate('fixture.initial.choices')
    patch(page, choices=choices[:2], action=None)
    expect(target(board, 'up')).to_have_count(0)
    assert not key(page, 'ArrowUp') and not key(page, 'ArrowDown')
    for delta in ((54, 0), (70, 70), (0, -80)):
        drag = Drag(page, board, touch)
        drag.move(delta)
        expect(board.locator('.is-highlighted')).to_have_count(0)
        drag.release()
        clear(board)
    assert len(events(page)) == before

    if touch:
        page.evaluate('scrollTo(0, 0)')
        cdp = page.context.new_cdp_session(page)
        start_x, start_y = middle(target(board, 'left'))
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': start_x, 'y': start_y}]})
        for offset in (20, 65, 115, 180):
            cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': start_x, 'y': start_y - offset}]})
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        page.wait_for_function('scrollY > 0', timeout=3000)
        clear(board)
        cdp.detach()
        drag = Drag(page, board, touch=True)
        drag.move(DIRECTIONS['right'])
        preview(board, 'right')
        drag.release(cancel=True)
        clear(board)
        cdp = page.context.new_cdp_session(page)
        start_x, start_y = middle(handle)
        outside = {'x': 5, 'y': start_y, 'id': 0}
        inside = {'x': start_x, 'y': start_y, 'id': 1}
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [outside]})
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [outside, inside]})
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [outside, {**inside, 'x': start_x + 80}]})
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        clear(board)
        cdp.detach()
    else:
        handle.evaluate("el => el.addEventListener('pointerdown', event => el.dataset.pointer = event.pointerId)")
        drag = Drag(page, board)
        drag.move(DIRECTIONS['right'])
        preview(board, 'right')
        handle.evaluate('el => el.releasePointerCapture(Number(el.dataset.pointer))')
        drag.move((85, 0))
        clear(board)
        drag.release()
    assert len(events(page)) == before

    patch(page, second=True)
    other = page.locator('#second').locator(BOARD)
    expect(other).to_be_visible()
    for replacement in (dict(questionId='new-id'), dict(presentationKey='new-showing'),
                        dict(choices=[choices[1], choices[0]]), dict(disabled=True), dict(visible=False)):
        drag = Drag(page, board, touch)
        drag.move(DIRECTIONS['left'])
        preview(board, 'left')
        expect(other.locator('.is-highlighted')).to_have_count(0)
        patch(page, **replacement)
        if 'visible' in replacement:
            expect(board).to_have_count(0)
        else:
            clear(board)
        if 'disabled' in replacement:
            expect(target(board, 'left')).to_be_disabled()
            handle.focus()
            assert not key(page, 'ArrowLeft')
        patch(page, questionId='q1', presentationKey='show1', choices=choices[:2], visible=True, disabled=False)
        expect(target(board, 'left')).to_have_attribute('data-option', 'keep')
        drag.release()
        clear(board)
        assert len(events(page)) == before, replacement

    patch(page, disabled=True)
    expect(target(board, 'left')).to_be_disabled()
    blocked = Drag(page, board, touch)
    blocked.move(DIRECTIONS['left'])
    blocked.release()
    clear(board)
    patch(page, disabled=False)
    target(board, 'left').focus()
    for selected in ('keep', None, 'missing', 'stop'):
        patch(page, selectedOptionId=selected)
        pressed = board.locator('[aria-pressed=true]')
        if selected in ('keep', 'stop'):
            expect(pressed).to_have_attribute('data-option', selected)
        else:
            expect(pressed).to_have_count(0)
        expect(target(board, 'left')).to_be_focused()
    patch(page, questionId='another', presentationKey='show2', prompt='Another question', selectedOptionId=None)
    expect(title).to_have_text('Another question')
    patch(page, questionId='q1', presentationKey='show3', prompt='How should archived cells behave?', selectedOptionId='keep')
    expect(board.locator('[aria-pressed=true]')).to_have_attribute('data-option', 'keep')
    assert len(events(page)) == before
    target(other, 'right').focus()
    page.keyboard.press('ArrowLeft')
    assert events(page)[before:] == [dict(kind='select', questionId='q2', presentationKey='second1', optionId='keep', method='keyboard')]
    assert not requests and not errors and page.url == original_url, (requests, errors, page.url)
    assert page.evaluate('fixture.formSubmissions === 0 && fixture.observedWrites === 0 && !localStorage.length && !sessionStorage.length')
    assert board.locator('a, form, input, [type=submit]').count() == 0
    page.close()
    print(f'{"Touch" if touch else "Mouse"}: directional, keyboard, stale/cancel, controlled, and isolation checks passed.', flush=True)


def demo_modified_arrows(browser, base, evidence):
    for profile, width in (('desktop', 1280), ('mobile', 390)):
        page = browser.new_page(viewport={'width': width, 'height': 900},
                                is_mobile=profile == 'mobile', has_touch=profile == 'mobile')
        start_demo(page, base)
        board = page.locator(BOARD)
        title = board.locator(TITLE)
        first_question = title.inner_text()
        posts = []
        page.on('request', lambda request: posts.append(request.post_data_json) if request.url.endswith('/answers') else None)
        page.evaluate('''() => window.addEventListener('keydown', event => {
          if (event.key === 'ArrowLeft') window.leftArrowConsumed = event.defaultPrevented;
        })''')
        for modifier in ('Shift', 'Alt'):
            before = len(posts)
            page.evaluate('''() => {
              document.activeElement.blur();
              window.leftArrowConsumed = null;
            }''')
            assert page.evaluate('document.activeElement === document.body')
            page.keyboard.press(f'{modifier}+ArrowLeft')
            assert page.evaluate('leftArrowConsumed === true'), (profile, modifier)
            expect(page.locator('#answered-count')).to_have_text('1')
            expect(title).to_be_visible()
            expect(title).not_to_have_text(first_question)
            assert len(posts) == before + 1, (profile, modifier, posts[before:])
            assert posts[-1]['method'] == 'keyboard' and posts[-1]['option_id'] == 'keep_running'
            if modifier == 'Shift':
                page.screenshot(path=evidence / f'demo-modified-arrow-{profile}.png')
            page.locator('#undo-button').click()
            expect(page.locator('#answered-count')).to_have_text('0')
            expect(title).to_have_text(first_question)
        page.close()
    print('Standalone modified arrows: Shift and Alt from body focus consume the key, post one keyboard answer and advance once on desktop and mobile.', flush=True)


def demo_guards(browser, base):
    page = browser.new_page()
    page.goto(base)
    assert not key(page, 'ArrowLeft')
    start_demo(page, base)
    session = '/api/sessions/' + page.url.split('#')[1]
    posts = []
    page.on('request', lambda request: posts.append(request.post_data_json) if request.url.endswith('/answers') else None)
    page.locator('#context-button').focus()
    assert not key(page, 'ArrowLeft')
    page.locator('#context-button').click()
    assert not key(page, 'ArrowLeft')
    page.locator('#source-dialog').focus()
    assert not key(page, 'ArrowLeft')
    page.locator('#close-source').click()
    page.locator('[data-tab=activity]').click()
    page.evaluate('document.activeElement.blur()')
    assert not key(page, 'ArrowLeft')
    page.locator('[data-tab=questions]').click()
    page.evaluate('document.activeElement.blur()')
    assert not key(page, 'ArrowLeft', repeat=True)
    assert not posts

    held = []
    page.route(base + session + '/answers', lambda route: held.append(route))
    page.evaluate('document.activeElement.blur()')
    assert page.evaluate('document.activeElement === document.body')
    with page.expect_request('**/answers'):
        page.keyboard.press('ArrowLeft')
    expect(page.locator('#status-text')).to_have_text('Saving your answer…')
    assert not key(page, 'ArrowRight')
    assert len(held) == 1
    held.pop().continue_()
    expect(page.locator('#answered-count')).to_have_text('1')
    expect(page.locator(BOARD).locator(TITLE)).not_to_have_text('When you archive a cell, what should happen to its jobs?')
    assert len(posts) == 1 and posts[0]['method'] == 'keyboard' and posts[0]['elapsed_ms'] >= 0 and posts[0]['option_id'] == 'keep_running'
    page.unroute(base + session + '/answers')
    page.locator('#undo-button').click()
    expect(page.locator('#answered-count')).to_have_text('0')
    board = page.locator(BOARD)
    target(board, 'left').focus()
    page.keyboard.press('ArrowDown')
    expect(board.locator(TITLE)).to_have_text('What doesn’t fit?')
    assert len(posts) == 1
    page.keyboard.press('ArrowRight')
    expect(board.locator(TITLE)).to_have_text('Tell us what would fit')
    for control in ('#response-text', '#response-reason', '#rejection-back'):
        page.locator(control).focus()
        assert not key(page, 'ArrowLeft')
    page.locator('#rejection-back').click()
    target(board, 'left').focus()
    page.keyboard.press('ArrowLeft')
    expect(page.locator('#answered-count')).to_have_text('1')
    assert len(posts) == 2
    page.locator('#undo-button').click()
    expect(page.locator('#answered-count')).to_have_text('0')

    def update_question(route):
        data = route.fetch().json()
        data['question']['version'] = f"{data['question']['version']}-updated"
        data['question']['text'] = 'A question that arrived during the gesture'
        data['question']['options'] = data['question']['options'][:2]
        data['counts']['ready'] = 99
        route.fulfill(json=data)

    drag = Drag(page, board)
    drag.move(DIRECTIONS['left'])
    preview(board, 'left')
    page.route(base + session, update_question)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.locator('#queue-note')).to_contain_text('99 questions ready')
    drag.release()
    expect(page.locator('#toast')).to_contain_text('That question changed')
    expect(board.locator(TITLE)).to_have_text('A question that arrived during the gesture')
    board.locator(HANDLE).focus()
    assert not key(page, 'ArrowUp')
    assert len(posts) == 2
    page.close()
    print('Standalone guards: body submits once, guarded arrows remain free, stale release does not save.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dist', type=Path)
    parser.add_argument('demo')
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    with serve_dist(args.dist) as host, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ['ASK_TEST_CHROMIUM'])
        parity(browser, host, args.demo, args.evidence)
        interaction(browser, host, touch=False)
        interaction(browser, host, touch=True)
        demo_modified_arrows(browser, args.demo, args.evidence)
        demo_guards(browser, args.demo)
        browser.close()
