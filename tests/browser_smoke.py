"""Run against a local server. Tests the participant and operator experiences."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright, expect


def main():
    output = Path('test-results')
    output.mkdir(exist_ok=True)
    errors = []
    base = os.getenv('TEST_BASE_URL','http://127.0.0.1:8000')
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv('ASK_TEST_CHROMIUM'))
        page = browser.new_page(base_url=base, viewport={'width':390,'height':844}, is_mobile=True, has_touch=True, device_scale_factor=1)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(base)
        expect(page.locator('#provider')).not_to_be_visible()
        expect(page.locator('#upload-button')).not_to_be_visible()
        assert 'document' not in page.inner_text('body').lower()
        page.screenshot(path=str(output / 'home-mobile.png'), full_page=True)
        page.click('#start-button')
        opening = 'When you archive a cell, what should happen to its jobs?'
        expect(page.locator('#question-title')).to_have_text(opening, timeout=15000)
        sid = page.url.split('#')[1]
        def snapshot():
            return page.request.get('/api/sessions/' + sid).json()
        def refresh():
            with page.expect_response(lambda response: response.url == base + '/api/sessions/' + sid):
                page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        def spatial_check():
            center = page.locator('#swipe-zone').bounding_box()
            cx,cy = center['x']+center['width']/2,center['y']+center['height']/2
            for direction in ['left','right','up','down']:
                loc = page.locator(f'#question-host [data-direction="{direction}"]')
                if not loc.count():
                    continue
                b = loc.bounding_box(); x,y=b['x']+b['width']/2,b['y']+b['height']/2
                assert {'left':x<cx and abs(y-cy)<2,'right':x>cx and abs(y-cy)<2,
                        'up':y<cy and abs(x-cx)<2,'down':y>cy and abs(x-cx)<2}[direction], (direction,b,center)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        calls_before = snapshot()['calls']
        assert snapshot()['phase'] == 'ready'
        spatial_check()
        page.screenshot(path=str(output / 'question-mobile.png'),full_page=True)
        for width in [320,1280]:
            page.set_viewport_size({'width':width,'height':900})
            spatial_check()
        page.screenshot(path=str(output / 'question-desktop.png'),full_page=True)
        # Three substantive directions; down opens rejection without committing.
        for direction in ['left','right','up']:
            option = page.locator(f'#question-host [data-direction="{direction}"]').get_attribute('data-option')
            page.locator('#swipe-zone').focus()
            page.keyboard.press('Arrow' + direction.title())
            expect(page.locator('#question-title')).not_to_have_text(opening)
            assert snapshot()['answers'][-1]['option_id'] == option
            assert snapshot()['answers'][-1]['method'] == 'keyboard'
            page.click('#undo-button')
            expect(page.locator('#question-title')).to_have_text(opening)
        for direction, reason in [('down','dont_care'), ('left','wrong_framing'), ('up','missing_option')]:
            page.locator('#swipe-zone').focus()
            page.keyboard.press('ArrowDown')
            expect(page.locator('#question-title')).to_have_text('What doesn’t fit?')
            assert snapshot()['counts']['answered'] == 0
            spatial_check()
            page.keyboard.press('Arrow' + direction.title())
            expect(page.locator('#question-title')).not_to_have_text('What doesn’t fit?')
            assert snapshot()['answers'][-1]['rejection_reason'] == reason
            page.click('#undo-button')
            expect(page.locator('#question-title')).to_have_text(opening)
        # Cancel/back records nothing, and typed drafts survive background refresh/reload.
        page.locator('[data-direction="down"]').click()
        page.click('#rejection-back')
        assert snapshot()['counts']['answered'] == 0
        page.locator('#swipe-zone').focus()
        page.keyboard.press('ArrowDown')
        page.keyboard.press('ArrowRight')
        expect(page.locator('#response-text')).to_be_visible()
        response = 'Keep scheduled jobs running, but ask about each manual job. <b>Exact words</b>'
        page.fill('#response-text', response)
        page.keyboard.press('ArrowLeft')
        assert snapshot()['counts']['answered'] == 0
        page.reload()
        expect(page.locator('#response-text')).to_have_value(response)
        page.select_option('#response-reason', 'missing_option')
        page.click('#response-form button[type="submit"]')
        expect(page.locator('#response-form')).not_to_be_visible()
        assert snapshot()['answers'][-1]['response_text'] == response
        page.click('#undo-button')
        expect(page.locator('#question-title')).to_have_text(opening)
        page.set_viewport_size({'width':390,'height':844})
        page.locator('#swipe-zone').scroll_into_view_if_needed()
        box=page.locator('#swipe-zone').bounding_box();x,y=box['x']+box['width']/2,box['y']+box['height']/2
        page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+20,y+4);page.mouse.up()
        assert snapshot()['counts']['answered']==0
        page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+70,y+70);page.mouse.up()
        assert snapshot()['counts']['answered']==0
        cdp=page.context.new_cdp_session(page)
        cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[{'x':x,'y':y}]})
        cdp.send('Input.dispatchTouchEvent',{'type':'touchMove','touchPoints':[{'x':x,'y':y+85}]})
        cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
        expect(page.locator('#question-title')).to_have_text('What doesn’t fit?')
        spatial_check()
        page.screenshot(path=str(output / 'rejection-mobile.png'), full_page=True)
        assert snapshot()['counts']['answered'] == 0
        page.click('#rejection-back')
        page.locator('#swipe-zone').scroll_into_view_if_needed()
        box=page.locator('#swipe-zone').bounding_box();x,y=box['x']+box['width']/2,box['y']+box['height']/2
        cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[{'x':x,'y':y}]})
        for offset in [20,40,65,85]:
            cdp.send('Input.dispatchTouchEvent',{'type':'touchMove','touchPoints':[{'x':x-offset,'y':y}]})
        cdp.send('Input.dispatchTouchEvent',{'type':'touchEnd','touchPoints':[]})
        expect(page.locator('#question-title')).not_to_have_text(opening)
        assert snapshot()['answers'][0]['option_id']=='keep_running'
        assert snapshot()['answers'][0]['alignment']=='supports_proposal'
        assert snapshot()['answers'][0]['method']=='swipe'
        # Participants get an explanation of consequences, with no source material.
        page.click('#context-button')
        expect(page.locator('#source-dialog')).to_be_visible()
        assert not page.locator('#source-content .document').count()
        assert '.md' not in page.locator('#source-dialog').inner_text()
        page.click('#close-source')
        for _ in range(4):
            spatial_check()
            old=page.locator('#question-title').text_content()
            page.locator('#question-host [data-direction="left"]').click()
            page.wait_for_function('(old) => document.querySelector("#question-title")?.textContent !== old', arg=old)
        assert snapshot()['counts']['answered']==5
        page.reload()
        expect(page.locator('#question-title')).to_be_visible()
        assert snapshot()['counts']['answered']==5
        expect(page.locator('[data-tab="documents"]')).not_to_be_visible()
        expect(page.locator('#export-side')).not_to_be_visible()
        # Usage is a session screen, with truthful unknown/partial totals.
        page.click('[data-tab="usage"]')
        expect(page.locator('#usage-summary')).to_contain_text('Practice mode uses no API tokens')
        assert page.locator('#usage-list .usage-cycle').count() > 0
        for metric in ['input_tokens', 'cached_input_tokens', 'output_tokens']:
            expect(page.locator(f'#usage-totals [data-token="{metric}"]')).to_have_text('0')
        usage_fixture = [
            dict(id='initial', kind='bootstrap', status='complete', started_at='2026-11-26T12:00:00Z',
                 model='test-model', elapsed_seconds=12, input_tokens=1000, cached_input_tokens=800, output_tokens=100, http_requests=1),
            dict(id='repair', kind='reconcile', status='failed', started_at='2026-11-26T12:01:00Z',
                 model='test-model', elapsed_seconds=120, input_tokens=2000, cached_input_tokens=500, output_tokens=200,
                 http_requests=2, repair_attempts=1, usage_missing={k:1 for k in ['input_tokens','cached_input_tokens','output_tokens']},
                 usage_attempts=[dict(attempt=1, status='invalid_output', input_tokens=2000, cached_input_tokens=500, output_tokens=200),
                                 dict(attempt=2, status='timeout', input_tokens=None, cached_input_tokens=None, output_tokens=None)]),
            dict(id='old', kind='expand', status='discarded', started_at='2026-11-26T12:02:00Z', input_tokens=400, output_tokens=50),
            dict(id='running', kind='expand', status='running', started_at='2026-11-26T12:03:00Z'),
        ]
        def mock_usage(route):
            data = route.fetch().json()
            data['provider'] = 'api'
            data['usage_history'] = usage_fixture
            route.fulfill(json=data)
        usage_url = base + '/api/sessions/' + sid
        page.route(usage_url, mock_usage)
        refresh()
        expect(page.locator('#usage-totals [data-token="input_tokens"]')).to_have_text('≥ 3,400')
        expect(page.locator('#usage-totals [data-token="cached_input_tokens"]')).to_have_text('≥ 1,300')
        expect(page.locator('#usage-totals [data-token="output_tokens"]')).to_have_text('≥ 350')
        expect(page.locator('[data-cycle="old"] [data-token="cached_input_tokens"]')).to_have_text('—')
        page.click('details[data-job="repair"] summary')
        expect(page.locator('details[data-job="repair"]')).to_contain_text('Request 2 · repair · timeout')
        refresh()
        assert page.locator('details[data-job="repair"]').get_attribute('open') is not None
        page.screenshot(path=str(output / 'usage-mobile.png'), full_page=True)
        for width in [320, 1280]:
            page.set_viewport_size({'width':width,'height':900})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(output / 'usage-desktop.png'), full_page=True)
        page.unroute(usage_url, mock_usage)
        refresh()
        page.set_viewport_size({'width':390,'height':844})
        page.click('[data-tab="activity"]')
        expect(page.locator('#activity-list li').first).to_be_visible()
        text=page.locator('#activity-view').inner_text().lower()
        assert 'document' not in text and '.md' not in text
        page.click('[data-tab="questions"]')
        page.locator('[data-direction="down"]').click()
        page.locator('[data-direction="right"]').click()
        page.fill('#response-text', response)
        page.select_option('#response-reason', 'missing_option')
        page.click('#response-form button[type="submit"]')
        expect(page.locator('#response-form')).not_to_be_visible()
        page.click('#review-mobile')
        expect(page.get_by_role('heading',name='Your part is done for now')).to_be_visible(timeout=20000)
        assert snapshot()['phase']=='waiting_planners'
        assert snapshot()['calls']==calls_before+1  # Only explicit handoff generated.
        assert any(a['kind']=='feedback' for a in snapshot()['artifacts'])
        assert 'document' not in page.locator('#question-host').inner_text().lower()
        page.screenshot(path=str(output/'handoff-mobile.png'),full_page=True)
        # Operator can provide follow-on documents and return to the same participant.
        page.goto(base+'/?setup=1#'+sid)
        page.click('[data-tab="documents"]')
        expect(page.locator('#artifact-list .document').first).to_be_visible()
        expect(page.locator('input[name="resolves"]').first).to_be_visible()
        page.locator('input[name="resolves"]').first.check()
        refresh()
        expect(page.locator('input[name="resolves"]').first).to_be_checked()
        with page.expect_download() as download:
            page.click('#export-artifacts')
        assert download.value.suggested_filename.endswith('.zip')
        page.fill('#planner-message','Keeping jobs running is infeasible with the chosen widget.')
        page.locator('#planner-files').set_input_files({'name':'constraints.md','mimeType':'text/markdown',
            'buffer':b'The widget cannot keep jobs running while hidden. Choose a different behavior.'})
        page.click('#planner-submit')
        page.click('[data-tab="questions"]')
        expect(page.locator('.change-context')).to_be_visible(timeout=20000)
        assert snapshot()['answers'][0]['option_id']=='keep_running'
        assert snapshot()['round_number']>=2
        assert any(a['kind']=='planner_document' for a in snapshot()['artifacts'])
        page.screenshot(path=str(output/'follow-on-mobile.png'),full_page=True)
        assert not errors,errors
        print('Browser checks passed: participant separation, spatial layout, reserved down rejection, reason selection, typed draft recovery, usage totals/repairs/unknowns, keyboard/touch, undo, prepared rounds, planner replies, revised choices, operator export; no JS errors.')
        browser.close()


if __name__=='__main__':
    main()
