"""Exercise the installed board in its production bundle and the real practice demo."""

import argparse
import json
import os
import re
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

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
APP_BOARD = '.question-card'
APP_HANDLE = '#swipe-zone'
APP_TITLE = '#question-title'
DIRECTIONS = {'left': (-100, 0), 'right': (100, 0), 'up': (0, -100), 'down': (0, 100)}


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
    def __init__(self, page, board, touch=False, handle_selector=HANDLE):
        self.page = page
        handle = board.locator(handle_selector)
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


def preview(board, direction, mobile=False):
    highlighted = board.locator('.highlight')
    expect(highlighted).to_have_count(1)
    expect(highlighted).to_have_attribute('data-direction', direction)
    expect(board.locator(HINT)).to_contain_text('Release to choose')
    if mobile:
        assert highlighted.evaluate("el => getComputedStyle(el).transform !== 'none'")
        for other in board.locator('button[data-direction]:not(.highlight)').all():
            assert other.evaluate('el => Number(getComputedStyle(el).opacity)') == 0


def clear(board, mobile=False):
    expect(board.locator('.highlight, .gesture-ready, .dragging')).to_have_count(0)
    assert board.locator(HANDLE).evaluate('element => element.style.transform') == ''
    expect(board.locator(HINT)).to_have_text('' if mobile else 'Tap an answer, use arrow keys, or drag toward it')


def geometry(page, board, directions, mobile=False):
    card = board.bounding_box()
    handle = board.locator(HANDLE)
    origin = target(board, 'up') if mobile else handle
    cx, cy = middle(origin)
    found = {'width': card['width']}
    if not mobile:
        box = handle.bounding_box()
        found['handle'] = [box['width'], box['height']]
    for direction in directions:
        control = target(board, direction)
        x, y = middle(control)
        box = control.bounding_box()
        position = direction
        if mobile:
            position = {'left': 'right', 'right': 'left', 'up': 'center', 'down': 'up'}[direction]
        assert {'left': x < cx and abs(y - cy) < 2, 'right': x > cx and abs(y - cy) < 2,
                'up': y < cy and abs(x - cx) < 2, 'down': y > cy and abs(x - cx) < 2,
                'center': abs(x - cx) < 2 and abs(y - cy) < 2}[position]
        assert card['x'] < box['x'] and box['x'] + box['width'] < card['x'] + card['width']
        assert control.evaluate('button => button.scrollWidth <= button.clientWidth')
        found[direction] = [round(x - cx, 2), round(y - cy, 2), round(box['width'], 2), round(box['height'], 2)]
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    return found


def start_demo(page, base):
    page.goto(base)
    expect(page.locator('#home')).to_be_visible()
    if not page.locator('#start-button').is_visible():
        page.locator('#new-session-panel > summary').click()
    page.locator('#start-button').click()
    expect(page.locator(APP_TITLE)).to_have_text(
        'When you archive a cell, what should happen to its jobs?', timeout=15000)


def session_path(page):
    return '/api/sessions/' + parse_qs(urlparse(page.url).query)['session'][0]


def reset_answer(page, base):
    response = page.request.post(base + session_path(page) + '/undo', data={'request_id': uuid4().hex})
    assert response.ok
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.locator('#answered-count')).to_have_text('0')


def preview_app_drag(page, board):
    drag = Drag(page, board)
    drag.move((-30, 0))
    handle = board.locator(HANDLE)
    expect(board.locator(HINT)).to_contain_text('Keep dragging')
    transform = handle.evaluate('node => new DOMMatrix(getComputedStyle(node).transform).m41')
    drag.move(DIRECTIONS['left'])
    expect(board.locator(HINT)).to_contain_text('Release to choose')
    expect(target(board, 'left')).to_have_class(re.compile(r'\bhighlight\b'))
    assert handle.evaluate('node => new DOMMatrix(getComputedStyle(node).transform).m41') < transform - 10
    return drag


def layouts(browser, host, demo, evidence):
    results = {}
    for width in (1280, 390, 320):
        mobile = width != 1280
        settings = dict(viewport={'width': width, 'height': 900}, device_scale_factor=1,
                        is_mobile=mobile, has_touch=mobile)
        standalone = browser.new_page(**settings)
        embed = browser.new_page(**settings)
        start_demo(standalone, demo)
        embed.goto(host)
        actual, packed = standalone.locator(APP_BOARD), embed.locator('#primary').locator(BOARD)
        expect(packed.locator(TITLE)).to_be_visible()
        initial = geometry(standalone, actual, DIRECTIONS, mobile)
        choices = [{'id': target(actual, direction).get_attribute('data-option'),
                    'label': target(actual, direction).locator('.option-label').inner_text()}
                   for direction in ('left', 'right', 'up')]
        lower = target(actual, 'down').locator('.option-label').inner_text()
        patch(embed, prompt=actual.locator(APP_TITLE).inner_text(), topic=actual.locator('.topic-pill').inner_text(),
              choices=choices, width=initial['width'], selectedOptionId=None, action={'id': 'lower', 'label': lower})
        expect(packed.locator(TITLE)).to_have_text(actual.locator(APP_TITLE).inner_text())
        match = geometry(embed, packed, DIRECTIONS, mobile)
        for key, value in initial.items():
            if key == 'width':
                assert abs(match[key] - value) <= 1, (width, key, initial, match)
            else:
                assert all(abs(a - b) <= 2 for a, b in zip(match[key], value)), (width, key, initial, match)
        results[str(width)] = match
        size = {1280: 'desktop', 390: 'mobile', 320: 'mobile-320'}[width]
        for page, board, label in ((standalone, actual, 'standalone'), (embed, packed, 'packed')):
            if mobile:
                drag = Drag(page, board, touch=True, handle_selector='[data-direction=down]')
                drag.move(DIRECTIONS['down'])
                preview(board, 'down', mobile=True)
            else:
                drag = preview_app_drag(page, board)
            board.screenshot(path=evidence / f'board-{size}-{label}.png', animations='disabled')
            drag.move((0, 0))
            drag.release()
            clear(board, mobile)
        if not mobile:
            long = 'Keep scheduled jobs running in the background ' * 3
            patch(embed, width=320, choices=[{'id': 'long', 'label': long},
                                             {'id': 'right', 'label': 'ContinuousBackgroundWork' * 3}], action=None)
            expect(target(packed, 'up')).to_have_count(0)
            expect(target(packed, 'down')).to_have_count(0)
            results['narrow desktop'] = geometry(embed, packed, ('left', 'right'))
            assert target(packed, 'left').locator('.option-label').bounding_box()['height'] > 3 * 18
        standalone.close()
        embed.close()
    (evidence / 'board-geometry.json').write_text(json.dumps(results, indent=2) + '\n')
    print('Shared desktop and mobile geometry, drag feedback, and narrow wrapping passed.', flush=True)


def key(page, key_name, control=None, **modifiers):
    init = {'key': key_name, **modifiers}
    event = "new KeyboardEvent('keydown', {...init, bubbles: true, cancelable: true})"
    if control is not None:
        return control.evaluate(f'(element, init) => !element.dispatchEvent({event})', init)
    return page.evaluate(f'init => !document.activeElement.dispatchEvent({event})', init)


def interaction(browser, host, evidence, mobile):
    page = browser.new_page(viewport={'width': 390 if mobile else 1000, 'height': 900},
                            is_mobile=mobile, has_touch=mobile)
    requests, errors = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(host, wait_until='networkidle')
    page.on('request', lambda request: requests.append(request.url))
    original_url = page.url
    board = page.locator('#primary').locator(BOARD)
    handle, title = board.locator(HANDLE), board.locator(TITLE)
    ids = {'left': 'keep', 'right': 'stop', 'up': 'ask', 'down': 'other'}
    expect(title).to_have_text('How should archived cells behave?')
    expect(handle).to_be_hidden() if mobile else expect(handle).to_be_visible()

    def start(direction='left'):
        return Drag(page, board, mobile, f'[data-direction={direction}]' if mobile else HANDLE)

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
        control.tap() if mobile else control.click()
        check_activation(before, direction, 'tap')

    for direction, delta in DIRECTIONS.items():
        before = len(events(page))
        drag = start(direction)
        drag.move(delta)
        preview(board, direction, mobile)
        assert len(events(page)) == before
        expect(page.locator('#outside')).not_to_have_class(re.compile(r'\bhighlight\b'))
        drag.release()
        clear(board, mobile)
        check_activation(before, direction, 'swipe')

    def ignore_arrow(key_name='ArrowRight', **kwargs):
        before = events(page)
        assert not key(page, key_name, **kwargs), (key_name, kwargs, 'ignored arrow was canceled')
        assert events(page) == before, (key_name, kwargs, 'ignored arrow emitted an intent')

    page.evaluate('document.activeElement.blur()')
    assert page.evaluate('document.activeElement === document.body')
    ignore_arrow()
    ignore_arrow(shiftKey=True)
    outside = page.locator('#outside')
    title.evaluate('element => element.tabIndex = -1')
    for control in (outside, page.get_by_role('textbox', name='Host input'), title):
        control.focus()
        expect(control).to_be_focused()
        ignore_arrow()
    assert outside.evaluate("element => getComputedStyle(element).display !== 'flex'")
    ignore_arrow(control=target(board, 'left'))

    target(board, 'left').focus()
    for modifier in ('shiftKey', 'altKey', 'ctrlKey', 'metaKey', 'repeat', 'isComposing'):
        ignore_arrow(**{modifier: True})
    for direction in DIRECTIONS:
        before = len(events(page))
        assert key(page, 'Arrow' + direction.title()), f'{direction} was not canceled'
        check_activation(before, direction, 'keyboard')
    outside.focus()
    page.keyboard.press('Tab')
    expect(target(board, 'up')).to_be_focused()
    if mobile:
        ignore_arrow(control=handle)
    else:
        handle.focus()
        expect(handle).to_be_focused()
    before = len(events(page))
    assert key(page, 'ArrowLeft')
    check_activation(before, 'left', 'keyboard')
    board.screenshot(path=evidence / f'embed-focused-arrow-{"mobile-answer" if mobile else "desktop-handle"}.png')
    for button_key in ('Enter', 'Space'):
        before = len(events(page))
        target(board, 'up').press(button_key)
        check_activation(before, 'up', 'keyboard')

    before = len(events(page))
    target(board, 'left').focus()
    choices = page.evaluate('fixture.initial.choices')
    patch(page, choices=choices[:2], action=None)
    expect(target(board, 'up')).to_have_count(0)
    expect(target(board, 'down')).to_have_count(0)
    expect(target(board, 'left')).to_be_focused()
    ignore_arrow('ArrowUp')
    ignore_arrow('ArrowDown')
    for delta in ((0, 20), (70, 70), (0, -100)):
        drag = start()
        drag.move(delta)
        expect(board.locator('.highlight')).to_have_count(0)
        drag.release()
        clear(board, mobile)
    assert len(events(page)) == before

    if mobile:
        drag = start('right')
        drag.move(DIRECTIONS['right'])
        preview(board, 'right', mobile)
        drag.release(cancel=True)
        clear(board, mobile)
    else:
        handle.evaluate("el => el.addEventListener('pointerdown', event => el.dataset.pointer = event.pointerId)")
        drag = start()
        drag.move(DIRECTIONS['right'])
        preview(board, 'right')
        handle.evaluate('el => el.releasePointerCapture(Number(el.dataset.pointer))')
        drag.move((110, 0))
        clear(board)
        drag.release()
    assert len(events(page)) == before

    patch(page, second=True)
    other = page.locator('#second').locator(BOARD)
    expect(other).to_be_visible()
    for replacement in (dict(questionId='new-id'), dict(presentationKey='new-showing'),
                        dict(choices=[choices[1], choices[0]]), dict(disabled=True), dict(visible=False)):
        drag = start()
        drag.move(DIRECTIONS['left'])
        preview(board, 'left', mobile)
        expect(other.locator('.highlight')).to_have_count(0)
        patch(page, **replacement)
        if 'visible' in replacement:
            expect(board).to_have_count(0)
        else:
            clear(board, mobile)
        patch(page, questionId='q1', presentationKey='show1', choices=choices[:2], visible=True, disabled=False)
        expect(target(board, 'left')).to_have_attribute('data-option', 'keep')
        drag.release()
        clear(board, mobile)
        assert len(events(page)) == before, replacement

    focus = target(board, 'left') if mobile else handle
    focus.focus()
    expect(focus).to_be_focused()
    patch(page, disabled=True)
    expect(target(board, 'left')).to_be_disabled()
    if not mobile:
        expect(handle).to_be_focused()
    ignore_arrow(control=focus)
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
    assert key(page, 'ArrowLeft'), 'second board did not cancel the handled key'
    assert events(page)[before:] == [dict(kind='select', questionId='q2', presentationKey='second1', optionId='keep', method='keyboard')]
    ignore_arrow(shiftKey=True)
    assert not requests and not errors and page.url == original_url, (requests, errors, page.url)
    assert page.evaluate('fixture.formSubmissions === 0 && fixture.observedWrites === 0 && !localStorage.length && !sessionStorage.length')
    assert board.locator('a, form, input, [type=submit]').count() == 0
    page.close()
    print(f'{"Mobile" if mobile else "Desktop"}: focused choice and lower-action arrows emitted and canceled; '
          'modified, off-control, disabled, and unavailable arrows did neither. '
          'Tab/Enter/Space, gestures, and board isolation passed.', flush=True)


def keyboard_visibility(browser, host, evidence, mobile):
    profile = 'mobile' if mobile else 'desktop'
    page = browser.new_page(viewport={'width': 390 if mobile else 1000, 'height': 900},
                            is_mobile=mobile, has_touch=mobile)
    try:
        page.goto(host)
        board = page.locator('#primary').locator(BOARD)
        left, handle = target(board, 'left'), board.locator(HANDLE)
        expect(left).to_be_visible()
        observed, expected = {}, {}
        handled = dict(canceled=True, intents=[dict(kind='select', questionId='q1', presentationKey='show1',
                                                   method='keyboard', optionId='stop')])
        ignored = dict(canceled=False, intents=[])

        def check(case, control, result):
            control.focus()
            expect(control).to_be_focused()
            before = len(events(page))
            canceled = key(page, 'ArrowRight')
            observed[case] = dict(canceled=canceled, intents=events(page)[before:])
            expected[case] = result

        page.evaluate('''() => {
          const dialog = document.createElement('dialog');
          dialog.id = 'unrelated-dialog';
          dialog.textContent = 'Host notice';
          document.body.append(dialog);
          dialog.show();
        }''')
        expect(page.locator('#unrelated-dialog[open]:not(:modal)')).to_be_visible()
        check('unrelated nonmodal dialog', left, handled)
        page.locator('#unrelated-dialog').evaluate('dialog => dialog.remove()')

        if not mobile:
            handle.evaluate('el => el.style.opacity = "0"')
            expect(handle).to_have_css('opacity', '0')
            check('transparent handle', handle, ignored)
            handle.evaluate('el => el.style.removeProperty("opacity")')
            board.evaluate('el => el.style.opacity = "0"')
            check('handle with transparent ancestor', handle, ignored)
            board.evaluate('el => el.style.removeProperty("opacity")')

        page.locator('#primary').evaluate('''primary => {
          const dialog = document.createElement('dialog');
          dialog.id = 'board-dialog';
          dialog.setAttribute('aria-label', 'Interview');
          dialog.style.cssText = 'width: min(820px, 100%); max-width: 100%; box-sizing: border-box; padding: 8px';
          primary.before(dialog);
          dialog.append(primary);
          dialog.showModal();
        }''')
        expect(page.locator(f'#board-dialog:modal {BOARD}')).to_be_visible()
        page.keyboard.press('Tab')
        check('board inside modal', left if mobile else handle, handled)
        print(f'{profile} keyboard visibility: {json.dumps(observed)}', flush=True)
        assert observed == expected, (profile, observed, expected)
        page.screenshot(path=evidence / f'embed-modal-focused-arrow-{profile}.png')
    finally:
        page.close()


def embedded_navigation(browser, host, mobile):
    page = browser.new_page(viewport={'width': 390 if mobile else 1280, 'height': 844},
                            is_mobile=mobile, has_touch=mobile)
    page.goto(host + '/?flow')
    board = page.locator(BOARD)
    title = board.locator(TITLE)
    opening = 'How should archived cells behave?'
    next_question = 'How should we show archived cells?'
    back = page.get_by_role('button', name='Back', exact=True)
    forward = page.get_by_role('button', name='Forward')
    finish = page.get_by_role('button', name='Finish session')
    expect(title).to_have_text(opening)
    expect(back).to_be_disabled()
    expect(forward).to_be_disabled()
    expect(back).to_contain_text('Back')
    expect(forward).to_contain_text('Forward')
    assert (finish.bounding_box()['y'] < title.bounding_box()['y']) == mobile
    menu = page.get_by_role('button', name='Open session menu')
    if mobile:
        menu.click()
        expect(page.get_by_role('dialog', name='Session menu')).to_be_visible()
        assert not key(page, 'ArrowLeft')
        page.get_by_role('button', name='Back to questions').click()
    else:
        expect(menu).to_have_count(0)

    finish.focus()
    expect(finish).to_be_focused()
    assert not key(page, 'ArrowDown') and not events(page)
    target(board, 'left').focus()
    page.keyboard.press('ArrowDown')
    expect(target(board, 'down')).to_contain_text('Don’t care')
    expect(title).to_have_text(opening)
    assert not events(page)
    back.focus()
    expect(back).to_be_focused()
    assert not key(page, 'ArrowRight') and not events(page)
    target(board, 'right').focus()
    page.keyboard.press('ArrowRight')
    field = board.locator('[data-part=response-text]')
    send = board.get_by_role('button', name='OK', exact=True)
    expect(field).to_be_focused()
    expect(send).to_be_disabled()
    field.fill('Preserve my exact answer.')
    expect(send).to_be_enabled()
    expect(field).to_be_focused()
    assert not key(page, 'ArrowLeft') and not events(page)
    send.focus()
    expect(send).to_be_focused()
    assert not key(page, 'ArrowRight') and not events(page)
    field.press('Shift+Enter')
    expect(field).to_have_value('Preserve my exact answer.\n')
    if mobile:
        page.set_viewport_size({'width': 390, 'height': 320})
        field.press('Enter')
        expect(field).to_have_value('Preserve my exact answer.\n\n')
        expect(page.locator('.practice-embed')).to_have_class(re.compile(r'\bkeyboard-open\b'))
        assert send.bounding_box()['y'] + send.bounding_box()['height'] <= 320
    assert not events(page)
    send.click()
    if mobile:
        page.set_viewport_size({'width': 390, 'height': 844})
    expect(title).to_have_text(next_question)
    assert events(page) == [dict(kind='select', questionId='q1', presentationKey='0', method='tap',
                                 optionId='none_fit', rejectionReason='other', responseText='Preserve my exact answer.')]
    back.click()
    expect(title).to_have_text(opening)
    expect(target(board, 'right')).to_have_attribute('aria-pressed', 'true')
    expect(board.locator('.previous-response')).to_contain_text('Preserve my exact answer.')
    forward.click()
    expect(title).to_have_text(next_question)
    page.go_back()
    expect(title).to_have_text(opening)
    page.go_forward()
    expect(title).to_have_text(next_question)
    assert len(events(page)) == 1
    target(board, 'left').focus()
    page.keyboard.press('ArrowDown')
    target(board, 'right').focus()
    page.keyboard.press('ArrowRight')
    board.locator('[data-part=response-text]').fill('Save this with Finish.')
    finish.click()
    page.wait_for_function("fixture.events.at(-1)?.kind === 'finish'")
    assert len(events(page)) == 3
    assert events(page)[-2]['responseText'] == 'Save this with Finish.'
    page.close()


def embedded_rejection_reasons(browser, host, mobile):
    page = browser.new_page(viewport={'width': 390 if mobile else 1280, 'height': 844},
                            is_mobile=mobile, has_touch=mobile)
    for direction, reason in (('left', 'wrong_framing'), ('up', 'missing_option'), ('down', 'dont_care')):
        page.goto(host + '/?flow')
        board = page.locator(BOARD)
        other = target(board, 'down')
        expect(other).to_contain_text('Other')
        other.tap() if mobile else other.click()
        expect(other).to_contain_text('Don’t care')
        expect(board.locator(TITLE)).to_have_text('How should archived cells behave?')
        assert not events(page)
        option = target(board, direction)
        option.tap() if mobile else option.click()
        expect(board.locator(TITLE)).to_have_text('How should we show archived cells?')
        [answer] = events(page)
        assert (answer['kind'], answer['questionId'], answer['optionId'], answer['rejectionReason'], answer['method']) == (
            'select', 'q1', 'none_fit', reason, 'tap')
        assert answer.get('responseText') is None
    page.close()


def demo_modified_arrows(browser, base, evidence):
    for profile, width in (('desktop', 1280), ('mobile', 390)):
        page = browser.new_page(viewport={'width': width, 'height': 900},
                                is_mobile=profile == 'mobile', has_touch=profile == 'mobile')
        start_demo(page, base)
        title = page.locator(APP_TITLE)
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
            reset_answer(page, base)
            expect(page.locator('#answered-count')).to_have_text('0')
            expect(title).to_have_text(first_question)
        page.close()
    print('Standalone modified arrows: Shift and Alt from body focus consume the key, post one keyboard answer and advance once on desktop and mobile.', flush=True)


def demo_guards(browser, base):
    page = browser.new_page()
    page.goto(base)
    assert not key(page, 'ArrowLeft')
    start_demo(page, base)
    session = session_path(page)
    posts = []
    page.on('request', lambda request: posts.append(request.post_data_json) if request.url.endswith('/answers') else None)
    page.locator('#finish-button').focus()
    assert not key(page, 'ArrowLeft')
    page.locator('#review-dialog').evaluate('dialog => dialog.showModal()')
    assert not key(page, 'ArrowLeft')
    page.locator('#close-review').click()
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
    expect(page.locator(APP_TITLE)).not_to_have_text('When you archive a cell, what should happen to its jobs?')
    assert len(posts) == 1 and posts[0]['method'] == 'keyboard' and posts[0]['elapsed_ms'] >= 0 and posts[0]['option_id'] == 'keep_running'
    page.unroute(base + session + '/answers')
    reset_answer(page, base)
    expect(page.locator('#answered-count')).to_have_text('0')
    board = page.locator(APP_BOARD)
    target(board, 'left').focus()
    page.keyboard.press('ArrowDown')
    expect(target(board, 'right')).to_contain_text('Let me type')
    expect(board.locator(APP_TITLE)).to_have_text('When you archive a cell, what should happen to its jobs?')
    assert len(posts) == 1
    page.keyboard.press('ArrowRight')
    expect(page.locator('#response-text')).to_be_visible()
    for control in ('#response-text', '#answer-back'):
        page.locator(control).focus()
        assert not key(page, 'ArrowLeft')
    page.locator('#answer-back').click()
    expect(target(board, 'right')).to_contain_text('Let me type')
    page.locator('#answer-back').click()
    expect(target(board, 'down')).to_contain_text('Other')
    target(board, 'left').focus()
    page.keyboard.press('ArrowLeft')
    expect(page.locator('#answered-count')).to_have_text('1')
    assert len(posts) == 2
    reset_answer(page, base)
    expect(page.locator('#answered-count')).to_have_text('0')

    def update_question(route):
        data = route.fetch().json()
        data['question']['version'] = f"{data['question']['version']}-updated"
        data['question']['text'] = 'A question that arrived during the gesture'
        data['question']['options'] = data['question']['options'][:2]
        data['counts']['ready'] = 99
        route.fulfill(json=data)

    drag = preview_app_drag(page, board)
    page.route(base + session, update_question)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page.locator('#queue-note')).to_contain_text('99 questions ready')
    drag.release()
    expect(page.locator('#toast')).to_contain_text('That question changed')
    expect(board.locator(APP_TITLE)).to_have_text('A question that arrived during the gesture')
    board.locator(APP_HANDLE).focus()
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
        layouts(browser, host, args.demo, args.evidence)
        interaction(browser, host, args.evidence, mobile=False)
        interaction(browser, host, args.evidence, mobile=True)
        keyboard_visibility(browser, host, args.evidence, mobile=False)
        keyboard_visibility(browser, host, args.evidence, mobile=True)
        embedded_navigation(browser, host, mobile=False)
        embedded_navigation(browser, host, mobile=True)
        embedded_rejection_reasons(browser, host, mobile=False)
        embedded_rejection_reasons(browser, host, mobile=True)
        demo_modified_arrows(browser, args.demo, args.evidence)
        demo_guards(browser, args.demo)
        browser.close()
