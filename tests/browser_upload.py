"""Document drop/picker selection reaches the session, without starting on drop."""
import os
from urllib.parse import urlparse, parse_qs
from playwright.sync_api import sync_playwright, expect


def main():
    base = os.getenv('TEST_BASE_URL', 'http://127.0.0.1:8000')
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1280, 'height': 900})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(base)
        expect(page.locator('#home')).to_be_visible()
        before = len(page.request.get(base+'/api/sessions').json())

        def drop(files):
            transfer = page.evaluate_handle('''files => {
                const dt = new DataTransfer();
                for (const [name,content] of files) dt.items.add(new File([content],name,{type:'text/markdown'}));
                return dt;
            }''', files)
            page.dispatch_event('#home', 'dragenter', {'dataTransfer': transfer})
            expect(page.locator('#start-form')).to_have_class(__import__('re').compile('files-dragging'))
            page.dispatch_event('#home', 'drop', {'dataTransfer': transfer})
            expect(page.locator('#start-button')).to_be_enabled()
            transfer.dispose()

        drop([['proposal.md', '# Proposal\nChoose a useful workflow.'], ['constraints.md', 'Keep it quick.']])
        expect(page.locator('#selected-documents li')).to_have_count(2)
        expect(page.locator('#title')).to_have_value('proposal')
        drop([['proposal.md', '# Updated proposal\nKeep this exact text: <b>choices</b>.']])
        expect(page.locator('#selected-documents li')).to_have_count(2)
        drop([['notes.md', 'Do not partially add this.'], ['empty.pdf', '']])
        expect(page.locator('#upload-error')).to_contain_text('empty')
        expect(page.locator('#selected-documents li')).to_have_count(2)
        page.get_by_role('button', name='Remove constraints.md', exact=True).click()
        page.locator('#documents').set_input_files({'name':'goals.md','mimeType':'text/markdown','buffer':b'Prefer fewer interruptions.'})
        expect(page.locator('#start-button')).to_be_enabled()
        expect(page.locator('#selected-documents li')).to_have_count(2)
        drop([['plan.pdf','%PDF-1.7\nOriginal file bytes.'],['notes.txt','Plain text attachment.']])
        page.locator('#documents').set_input_files({'name':'diagram.png','mimeType':'image/png','buffer':b'\x89PNG\x00\xff'})
        expect(page.locator('#start-button')).to_be_enabled()
        expect(page.locator('#selected-documents li')).to_have_count(5)
        assert len(page.request.get(base+'/api/sessions').json()) == before
        page.click('#start-button')
        expect(page.locator('#question-title')).to_be_visible(timeout=20000)
        sid = parse_qs(urlparse(page.url).query)['session'][0]
        stored = page.request.get(base+'/api/sessions/'+sid).json()
        originals={doc['name']:doc for doc in stored['originals']}
        assert set(originals)=={'proposal.md','goals.md','plan.pdf','notes.txt','diagram.png'}
        assert page.request.get(base+'/api/files/'+originals['proposal.md']['attachment_id']).body() == b'# Updated proposal\nKeep this exact text: <b>choices</b>.'
        assert page.request.get(base+'/api/files/'+originals['plan.pdf']['attachment_id']).body() == b'%PDF-1.7\nOriginal file bytes.'
        assert page.request.get(base+'/api/files/'+originals['diagram.png']['attachment_id']).body() == b'\x89PNG\x00\xff'
        assert set(stored['question']['sources']) <= set(originals)
        # Mobile creation offers the same picker and starts with a clean selection.
        page.set_viewport_size({'width':390,'height':844})
        page.wait_for_timeout(100)
        page.click('#mobile-menu-button')
        page.click('#mobile-sessions-link')
        expect(page.locator('#home')).to_be_visible()
        page.locator('#new-session-panel > summary').click()
        expect(page.locator('#upload-button')).to_be_visible()
        expect(page.locator('#selected-documents li')).to_have_count(0)
        page.locator('#documents').set_input_files({'name':'phone.docx','mimeType':'application/octet-stream','buffer':b'PK\x03\x04\x00\xff'})
        expect(page.locator('#start-button')).to_be_enabled()
        page.click('#start-button')
        expect(page.locator('#question-title')).to_be_visible(timeout=20000)
        phone_id = parse_qs(urlparse(page.url).query)['session'][0]
        phone_doc=page.request.get(base+'/api/sessions/'+phone_id).json()['originals'][0]
        assert phone_doc['name']=='phone.docx'
        assert page.request.get(base+'/api/files/'+phone_doc['attachment_id']).body()==b'PK\x03\x04\x00\xff'
        assert not errors, errors
        print('Upload checks passed: page drops, file picker, replacement, removal, validation, no creation on drop, exact session sources, mobile creation.')
        browser.close()


if __name__ == '__main__':
    main()
