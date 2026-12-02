"""Exercise independent library, PDF reading, PPUBS failures and cached text in Chrome."""
from contextlib import closing
from pathlib import Path
import shutil
from unittest.mock import patch

import pymupdf
from playwright.sync_api import sync_playwright, expect

import dashboard_reader as reader
import dashboard_documents as documents
from dashboard_database import connect
from test_documents import DocumentTests, sample_pdf
from test_reader import RAW, NUMBER
from dashboard_ppubs import convert_document, PublicationChoices


def main():
    harness = DocumentTests()
    harness.setUp()
    output = Path(__file__).resolve().parents[2] / 'outputs/independent-reader'
    output.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=shutil.which('chromium'))
            page = browser.new_page(viewport={'width': 1500, 'height': 1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            folder_names = iter(['审查', '第一次通知'])
            page.on('dialog', lambda dialog: dialog.accept(next(folder_names)) if dialog.type=='prompt' else dialog.accept())
            page.goto(harness.base)
            expect(page.locator('h1')).to_have_text('我的专利文献')
            page.locator('#libraryPdf').set_input_files({'name': '阅读测试.pdf', 'mimeType': 'application/pdf', 'buffer': sample_pdf()})
            expect(page.locator('#documentStatus')).to_contain_text('识别完成', timeout=60000)
            expect(page.locator('#leftPane .claim')).to_have_count(3)
            expect(page.locator('[data-tab="fees"]')).to_have_count(0)
            assert 'library=1' in page.url
            tagged_reader = page.url
            page.locator('#editTags').click()
            fields = page.locator('#tagFields textarea')
            expect(fields).to_have_count(5)
            for index, keyword in enumerate(['磁性元件', 'LLC 变换器', '电感', '控制', '磁芯，绕组']):
                fields.nth(index).fill(keyword)
            page.locator('#saveTags').click()
            expect(page.locator('#tagsError')).to_contain_text('最多保存 5 个')
            fields.nth(4).fill('磁芯')

            page.locator('#saveTags').click()
            expect(page.locator('#keywords .tag')).to_have_count(5)
            page.reload()
            expect(page.locator('#keywords')).to_contain_text('LLC 变换器')
            page.goto(harness.base)
            page.locator('#librarySearch').fill('llc')
            expect(page.locator('.library-card')).to_have_count(1)
            page.goto(harness.base+'/files.html')
            page.locator('#search').fill('磁性元件')
            expect(page.locator('#items .file-row')).to_have_count(1)
            with closing(connect()) as conn, conn:
                record = conn.execute('SELECT id,tags FROM reading_items').fetchone()
                legacy = record['tags']+'，旧版第六个词'
                conn.execute('UPDATE reading_items SET tags=? WHERE id=?', (legacy, record['id']))
            rejected = page.request.patch(harness.base+'/api/reader/tags', params={'id':record['id'],'scope':'library'},
                                          data={'previous':legacy,'tags':legacy})
            assert rejected.status == 400
            page.goto(tagged_reader)
            page.locator('#editTags').click()
            expect(fields).to_have_count(6)
            expect(fields.last).to_have_value('旧版第六个词')
            for field in fields.all():
                field.fill('')
            page.locator('#saveTags').click()
            expect(page.locator('#tagsDialog')).not_to_be_visible()
            assert not page.request.get(harness.base+'/api/files',params={'action':'catalog','q':'磁性元件'}).json()['items']
            page.goto(harness.base+'/files.html')
            expect(page.locator('#title')).to_have_text('全部专利文件')
            expect(page.locator('#items')).to_contain_text('阅读测试')
            assert page.request.get(harness.base+'/api/files?id=null&action=catalog').ok
            tree=page.locator('#tree')
            tree.get_by_role('button', name='CN123456789A', exact=True).click()
            for folder in ['审查','第一次通知']:
                page.locator('#mkdir').click()
                expect(tree.locator('[aria-current]')).to_have_text(folder)
            tree.get_by_role('button',name='审查',exact=True).click()
            tree.get_by_role('button',name='第一次通知',exact=True).evaluate("""element=>{
                const transfer=new DataTransfer();
                transfer.items.add(new File(['notice'],'通知.txt'));
                element.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:transfer}));
            }""")
            tree.get_by_role('button',name='第一次通知',exact=True).click()
            expect(page.locator('#items')).to_contain_text('通知.txt')
            tree.get_by_role('button', name='折叠 审查').click()
            expect(tree.get_by_role('button', name='第一次通知', exact=True)).to_have_count(0)
            tree.get_by_role('button', name='展开 审查').click()
            expect(tree.locator('[aria-current]')).to_have_text('第一次通知')
            page.locator('#removeFolder').click()
            expect(tree.locator('[aria-current]')).to_have_text('CN123456789A')
            expect(tree.get_by_role('button', name='审查', exact=True)).to_have_count(0)
            page.locator('#return').click()
            page.locator('#fileLab').click()
            expect(page.locator('#number')).to_contain_text('CN123456789A')
            page.locator('#fee').click()
            page.locator('#picker').set_input_files({'name':'回执.txt','mimeType':'text/plain','buffer':b'receipt'})
            expect(page.locator('#items')).to_contain_text('回执.txt')
            page.locator('#crumb button').first.click()
            page.locator('#search').fill('回执')
            expect(page.locator('#items')).to_contain_text('年费/回执.txt')
            page.locator('#items').get_by_role('button', name='删除').click()
            expect(page.locator('#message')).to_have_text('没有找到匹配项')
            page.locator('#return').click()
            expect(page.locator('#leftPane .claim')).to_have_count(3)
            page.screenshot(path=str(output / 'pdf-reader.png'))
            page.get_by_role('link', name='返回文献库').last.click()
            expect(page.locator('.library-card')).to_have_count(1)
            page.locator('#addNumber').click()
            page.locator('#newNumber').fill(NUMBER[:-2])
            with patch.object(reader.PpubsClient, 'fetch', side_effect=ValueError('测试网络不可达，本地内容仍可阅读')):
                page.locator('#createItem').click()
                expect(page.locator('#patentTitle')).to_have_text(NUMBER[:-2])
                expect(page.locator('#onlineStatus')).to_contain_text('测试网络不可达', timeout=10000)
            def resolve(number):
                if number.endswith('A1'):
                    return convert_document(RAW, NUMBER)
                raise PublicationChoices([{'publicationNumber': NUMBER}, {'publicationNumber': 'US20250337340A9'}])
            with patch.object(reader.PpubsClient, 'fetch', side_effect=resolve), patch.object(
                    reader.PpubsClient, 'download_pdf', side_effect=ValueError('测试原文图像服务不可达')) as download:
                page.locator('#fetchText').click()
                expect(page.locator('#versionChoices')).to_be_visible(timeout=10000)
                download.assert_not_called()
                page.locator(f'[data-version="{NUMBER}"]').click()
                expect(page.locator('#pdfDownloadStatus')).to_contain_text('测试原文图像服务不可达', timeout=10000)
                download.assert_called_once_with(NUMBER)
                expect(page.locator('#onlineStatus')).to_contain_text('已缓存', timeout=10000)
                expect(page.locator('#leftPane .claim')).to_have_count(2)
                expect(page.locator('#leftPane .claim.dependent')).to_have_count(1)
                page.locator('#leftPane [data-tab="basic"]').click()
                expect(page.locator('#leftPane')).to_contain_text('IPC 分类号（PPUBS 检索字段）')
                page.locator('#leftPane [data-tab="claims"]').click()
                expect(page.locator('#rightPane')).to_contain_text('[0002]')
            with patch.object(reader.PpubsClient, 'fetch', side_effect=AssertionError('Cache read must be offline')):
                page.reload()
                expect(page.locator('#leftPane .claim')).to_have_count(2)
                expect(page.locator('#rightPane')).to_contain_text('[0001]')
                with page.expect_popup() as event:
                    page.locator('#popout').click()
                popup = event.value
                expect(popup.locator('#rightPane')).to_contain_text('[0002]')
                popup.close()
            page.screenshot(path=str(output / 'cached-text.png'))
            with patch.object(reader.PpubsClient, 'download_pdf', return_value=sample_pdf()):
                page.locator('#fetchPdf').click()
                expect(page.locator('#documentStatus')).to_contain_text('原 PDF 已就绪', timeout=60000)
                expect(page.locator('#rightPane [data-figure]')).to_have_count(1)
                expect(page.locator('#fetchPdf')).to_be_disabled()
                expect(page.locator('#usePdf')).to_be_disabled()
                page.locator('#rightPane [data-tab="pdf"]').click()
                expect(page.locator('#rightPane iframe')).to_be_visible()
                page.locator('#rightPane [data-tab="drawings"]').click()
                expect(page.locator('#leftPane .claim')).to_have_count(2)
                page.screenshot(path=str(output / 'downloaded-drawings.png'))

            page.reload()
            expect(page.locator('#leftPane .claim')).to_have_count(2)
            expect(page.locator('#rightPane [data-figure]')).to_have_count(1)
            page.get_by_role('link', name='返回文献库').last.click()
            numbered = convert_document({**RAW, 'intlPubClassificationPrimary': ['H01F27/28 20060101 H01F027/28'],
                                         'descriptionHtml': '<p>[0001] A transformer (104). A middle member 116B.</p>'}, NUMBER)
            with pymupdf.open(stream=sample_pdf()) as fixture:
                fixture[-1].insert_text((220, 175), '116B', fontsize=18)
                numbered_pdf = fixture.tobytes()
            label = {'text': '104', 'source': 'ocr', 'confidence': 95, 'box': [.3, .4, .05, .02]}
            with patch.object(reader.PpubsClient, 'fetch', return_value=numbered) as fetch, patch.object(
                    reader.PpubsClient, 'download_pdf', return_value=numbered_pdf) as download, patch.object(
                    documents, 'neural_labels', return_value=[label]) as ocr:
                page.locator('#addNumber').click()
                page.locator('#newNumber').fill(NUMBER)
                page.locator('#createItem').click()
                expect(page.locator('#leftPane .claim')).to_have_count(2)
                expect(page.locator('#rightPane [data-figure]')).to_have_count(1, timeout=60000)
                page.reload()
                expect(page.locator('#rightPane [data-figure]')).to_have_count(1)
                page.locator('#leftPane [data-tab="basic"]').click()
                expect(page.locator('#leftPane')).to_contain_text('IPC 分类号（公开文献）')
                expect(page.locator('#leftPane')).to_contain_text('H01F 27/28 (2006.01)')
                page.locator('#leftPane [data-tab="claims"]').click()
                page.locator('#leftPane [data-reference="116B"]').last.click()
                expect(page.locator('#rightPane .number-box[title="116B"]')).to_have_count(1)
                ocr.assert_not_called()
                page.locator('#leftPane [data-reference="104"]').last.click()
                expect(page.locator('#rightPane .number-box')).to_have_count(1, timeout=10000)
                page.locator('#rightPane [data-drawing-reference="104"]').click()
                expect(page.locator('#leftPane .claim-body .reference.selected')).to_have_text('transformer')
                page.locator('#leftPane [data-tab="description"]').click()
                expect(page.locator('#leftPane .paragraph-body .reference.selected')).to_have_text('transformer (104)')
                page.locator('#leftPane [data-tab="claims"]').click()
                page.locator('#leftPane .claim-body .reference.selected').click()
                expect(page.locator('#rightPane .number-box[title="104"]')).to_be_visible()
                with page.expect_popup() as second_screen:
                    page.locator('#popout').click()
                popup = second_screen.value
                popup.locator('#rightPane [data-drawing-reference="116B"]').click()
                expect(page.locator('#leftPane .paragraph-body .reference.selected')).to_have_text('middle member 116B')
                expect(popup.locator('#rightPane [data-figure]')).to_be_visible()
                popup.close()
                ocr_calls = ocr.call_count
                assert ocr_calls == 1, ocr_calls
                page.reload()
                page.locator('#leftPane [data-reference="104"]').last.click()
                expect(page.locator('#rightPane .number-box')).to_have_count(1)
                assert ocr.call_count == ocr_calls
                fetch.assert_called_once_with(NUMBER)
                download.assert_called_once_with(NUMBER)
            page.get_by_role('link', name='返回文献库').last.click()
            expect(page.locator('.library-card')).to_have_count(3)
            page.screenshot(path=str(output / 'library.png'))
            page.set_viewport_size({'width': 390, 'height': 844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path=str(output / 'library-mobile.png'), full_page=True)
            with closing(connect()) as conn:
                assert conn.execute('SELECT COUNT(*) FROM patents').fetchone()[0] == 1
                assert conn.execute('SELECT COUNT(*) FROM fees').fetchone()[0] == 0
                assert conn.execute('SELECT COUNT(*) FROM reading_items').fetchone()[0] == 3
            assert not errors, errors
            browser.close()
            print('PASS: independent PDF library, no fee prerequisite, PPUBS failure, version selection, structured cached text, PDF download failure/retry, drawing panel, offline reload, popup and mobile layout')
    finally:
        reader._WORKER.submit(lambda: None).result(timeout=10)
        harness.tearDown()


if __name__ == '__main__':
    main()
