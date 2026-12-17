"""Mobile edge-pull layout, gesture feedback, cancellation, and keyboard viewport."""
import os
from pathlib import Path
from urllib.parse import urlparse,parse_qs
from playwright.sync_api import sync_playwright,expect


def main():
    base=os.getenv('TEST_BASE_URL','http://127.0.0.1:8000')
    output=Path('test-results');output.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser=p.chromium.launch()
        page=browser.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
        errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(base)
        expect(page.locator('#home')).to_be_visible()
        if not page.locator('#start-button').is_visible():page.locator('#new-session-panel > summary').click()
        page.click('#start-button')
        expect(page.locator('#question-title')).to_be_visible(timeout=20000)
        sid=parse_qs(urlparse(page.url).query)['session'][0]
        snapshot=lambda: page.request.get(base+'/api/sessions/'+sid).json()
        question=page.locator('#question-title').inner_text()
        initial_calls=snapshot()['calls']
        def bounded():
            assert page.evaluate('document.documentElement.scrollHeight <= innerHeight + 1')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            for selector in ['#question-title','#question-host [data-direction]','#answer-back','#answer-forward','#finish-button','#mobile-menu-button']:
                for loc in page.locator(selector).all():
                    b=loc.bounding_box()
                    assert b and b['y']>=0 and b['y']+b['height']<=page.viewport_size['height']+1,(selector,b,page.viewport_size)
                    assert b['x']>=0 and b['x']+b['width']<=page.viewport_size['width']+1,(selector,b,page.viewport_size)
            assert page.locator('.question-card').evaluate('(el)=>el.scrollHeight <= el.clientHeight+2')
        for width,height in [(390,844),(320,568),(375,667),(740,360)]:
            page.set_viewport_size({'width':width,'height':height})
            page.wait_for_timeout(80)
            bounded()
            page.screenshot(path=str(output/f'mobile-pull-{width}-{height}.png'))
        page.set_viewport_size({'width':390,'height':844})
        page.wait_for_timeout(80)
        expect(page.locator('.view-tabs')).not_to_be_visible()
        expect(page.locator('#history-panel')).not_to_be_visible()
        expect(page.locator('#mobile-menu-button')).to_be_visible()
        expect(page.locator('#answer-back')).to_contain_text('Back')
        expect(page.locator('#answer-forward')).to_contain_text('Forward')
        top=page.locator('[data-direction=down]')
        expect(top).to_contain_text('Other')
        assert top.bounding_box()['y']<page.locator('[data-direction=up]').bounding_box()['y']
        cdp=page.context.new_cdp_session(page)
        def start(loc):
            b=loc.bounding_box();x=b['x']+b['width']/2;y=b['y']+b['height']/2
            cdp.send('Input.dispatchTouchEvent',{'type':'touchStart','touchPoints':[{'x':x,'y':y}]})
            return x,y
        def move(x,y):cdp.send('Input.dispatchTouchEvent',{'type':'touchMove','touchPoints':[{'x':x,'y':y}]})
        def release(cancel=False):
            cdp.send('Input.dispatchTouchEvent',{'type':'touchCancel' if cancel else 'touchEnd','touchPoints':[]})
            expect(page.locator('.gesture-active')).to_have_count(0)
        # A short held pull previews but springs back without answering.
        x,y=start(top);move(x,y+22)
        page.wait_for_timeout(120)
        low=float(top.evaluate("el=>el.style.getPropertyValue('--selection')"))
        assert 0<low<1
        release()
        expect(page.locator('#question-title')).to_have_text(question)
        assert snapshot()['counts']['answered']==0
        # Outward and cancelled pulls cannot select a different edge.
        x,y=start(top);move(x,y-70);release()
        assert snapshot()['counts']['answered']==0
        x,y=start(top);move(x,y+100);release(cancel=True)
        assert snapshot()['counts']['answered']==0
        # Pull inward: stronger light and magnetic movement, then local exception.
        x,y=start(top);move(x,y+25)
        page.wait_for_timeout(70)
        low=float(top.evaluate("el=>el.style.getPropertyValue('--selection')"))
        move(x,y+100)
        page.wait_for_timeout(70)
        assert float(top.evaluate("el=>el.style.getPropertyValue('--selection')"))>low
        assert top.evaluate('el=>getComputedStyle(el).transform')!='none'
        expect(page.locator('.question-card')).to_have_class(__import__('re').compile('gesture-ready'))
        transform100=top.evaluate('el=>new DOMMatrix(getComputedStyle(el).transform).m42')
        move(x,y+145)
        page.wait_for_timeout(70)
        assert top.evaluate('el=>new DOMMatrix(getComputedStyle(el).transform).m42')>transform100+40, (x,y,transform100,top.evaluate('el=>getComputedStyle(el).transform'))
        assert page.locator('[data-direction=left]').evaluate('el=>Number(getComputedStyle(el).opacity)')==0
        page.screenshot(path=str(output/'mobile-pull-armed.png'))
        release()
        expect(page.locator('[data-direction=down]')).to_contain_text('Don’t care')
        expect(page.locator('#question-title')).to_have_text(question)
        assert snapshot()['counts']['answered']==0 and snapshot()['calls']==initial_calls
        # Let me type sits LEFT and is pulled RIGHT.
        typing=page.locator('[data-direction=right]')
        assert typing.bounding_box()['x']<page.locator('[data-direction=up]').bounding_box()['x']
        x,y=start(typing);move(x+100,y);release()
        expect(page.locator('#response-text')).to_be_visible()
        expect(page.locator('#question-title')).to_have_text(question)
        expect(page.get_by_role('button', name='OK', exact=True)).to_be_disabled()
        page.fill('#response-text','Keep existing work, but ask about new jobs.')
        page.screenshot(path=str(output/'mobile-typing.png'))
        # Exercise a reduced visible viewport (keyboard), retaining both controls.
        page.set_viewport_size({'width':390,'height':320})
        page.wait_for_timeout(80)
        for selector in ['#question-title','#response-text','#send-text-button','#finish-button']:
            b=page.locator(selector).bounding_box()
            assert b['y']>=0 and b['y']+b['height']<=320+1,(selector,b)
        assert page.evaluate('document.documentElement.scrollHeight <= innerHeight+1')
        page.screenshot(path=str(output/'mobile-typing-keyboard-space.png'))
        page.locator('#response-text').press('Enter')
        assert snapshot()['counts']['answered']==0  # Mobile Enter makes a new line.
        page.click('#send-text-button')
        expect(page.locator('#response-form')).not_to_be_visible()
        assert snapshot()['counts']['answered']==1
        assert snapshot()['answers'][-1]['question_text']==question
        assert snapshot()['answers'][-1]['rejection_reason']=='other'
        assert snapshot()['calls']==initial_calls
        page.set_viewport_size({'width':390,'height':844})
        page.wait_for_timeout(80)
        # Back returns to Other, displaying the exact saved selection and text.
        next_question=page.locator('#question-title').inner_text()
        saved_answer=snapshot()['answers'][-1]
        page.click('#answer-back')
        expect(page.locator('#question-title')).to_have_text(question)
        expect(page.locator('[data-direction=right]')).to_have_attribute('aria-pressed','true')
        expect(page.locator('.previous-response')).to_contain_text(saved_answer['response_text'])
        assert snapshot()['counts']['answered']==0
        expect(page.locator('#answer-forward')).to_be_enabled()
        page.reload()
        expect(page.locator('.previous-response')).to_contain_text(saved_answer['response_text'])
        page.click('#answer-forward')
        expect(page.locator('#question-title')).to_have_text(next_question)
        assert snapshot()['answers'][-1]['id']==saved_answer['id']
        # Native browser history follows the same path, with no API generation.
        page.go_back()
        expect(page.locator('[data-direction=right]')).to_have_attribute('aria-pressed','true')
        page.go_back()
        expect(page.locator('[data-direction=down]')).to_contain_text('Other')
        expect(page.locator('[data-direction=down]')).to_have_attribute('aria-pressed','true')
        page.go_forward()
        expect(page.locator('[data-direction=right]')).to_have_attribute('aria-pressed','true')
        page.go_forward()
        expect(page.locator('#question-title')).to_have_text(next_question)
        assert snapshot()['answers'][-1]['id']==saved_answer['id']
        assert snapshot()['calls']==initial_calls
        # Choosing the same saved text preserves the response ID and forward path.
        page.click('#answer-back')
        expect(page.locator('[data-direction=right]')).to_have_attribute('aria-pressed','true')
        page.click('[data-direction=right]')
        expect(page.locator('#response-text')).to_have_value(saved_answer['response_text'])
        page.click('#send-text-button')
        expect(page.locator('#question-title')).to_have_text(next_question)
        expect(page.locator('#finish-button')).to_be_enabled()
        assert snapshot()['answers'][-1]['id']==saved_answer['id']
        # Editing replaces the forward branch while keeping an audit of the old answer.
        page.click('#answer-back')
        expect(page.locator('[data-direction=right]')).to_have_attribute('aria-pressed','true')
        page.click('[data-direction=right]')
        page.fill('#response-text','A different preference.')
        page.click('#send-text-button')
        expect(page.locator('#question-title')).to_have_text(next_question)
        expect(page.locator('#answer-forward')).to_be_disabled()
        assert snapshot()['answers'][-1]['id']!=saved_answer['id']
        assert snapshot()['answers'][-1]['response_text']=='A different preference.'
        page.screenshot(path=str(output/'mobile-fullscreen.png'))
        page.click('#mobile-menu-button');page.click('[data-mobile-view=history]')
        expect(page.locator('#history-panel')).to_be_visible()
        page.click('#history-panel > summary');page.click('[data-rewind=""]')
        page.click('#mobile-menu-button');page.click('[data-mobile-view=questions]')
        expect(page.locator('#question-title')).to_have_text(question)
        assert snapshot()['calls']==initial_calls
        bounded()
        # A quick deliberate flick can commit before the long-pull threshold.
        page.emulate_media(reduced_motion='reduce')
        top=page.locator('[data-direction=down]')
        x,y=start(top);move(x,y+44);release()
        expect(page.locator('[data-direction=down]')).to_contain_text('Don’t care')
        assert snapshot()['counts']['answered']==0 and snapshot()['calls']==initial_calls
        page.click('[data-direction=down]')
        expect(page.locator('#question-title')).not_to_have_text(question)
        page.click('#answer-back')
        expect(page.locator('[data-direction=down]')).to_have_attribute('aria-pressed','true')
        # Finishing while merely reviewing retains the unchanged saved answer.
        page.click('#finish-button')
        expect(page.locator('#finish-button')).to_be_disabled()
        expect(page.locator('.waiting')).to_be_visible()
        assert snapshot()['counts']['answered']==1
        assert not errors,errors
        print('Mobile checks passed: bounded layouts, inward edge pulls, progressive feedback, snapping/cancellation, exception typing, keyboard space, menu/rewind; no generation during interaction.')
        browser.close()

if __name__=='__main__':main()
