"""Local family register, manuscript selection, and text review regression tests."""
import base64
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

import patent_dashboard.config as cfg
from patent_dashboard.database import initialize_database
from patent_dashboard.excel.workbook import build_xlsx
from patent_dashboard.web.server import PatentHandler
from patent_dashboard.reading.word import A, R, W


def word(text):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'+escape(text)+'</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


def numbered_word():
    from xml.etree import ElementTree as ET

    document = ET.Element(W+'document')
    body = ET.SubElement(document, W+'body')
    for text, number, image in [
        ('BACKGROUND',False,False),
        ('The magnetic core 100 and switch Q1 are shown in FIGS. 1 through 2A.',True,False),
        ('WHAT IS CLAIMED IS:',False,False),('1. A magnetic core (100).',False,False),
        ('2. The core of claim 1, comprising a winding.',False,False),
        ('ABSTRACT',False,False),('An abstract outside the claims.',False,False),
        ('Drawings',False,False),('',False,True),('FIG. 1',False,False),
        ('',False,True),('FIG. 2A',False,False),
    ]:
        p = ET.SubElement(body,W+'p')
        if number:
            props = ET.SubElement(ET.SubElement(p,W+'pPr'),W+'numPr')
            ET.SubElement(props,W+'numId',{W+'val':'1'})
        run = ET.SubElement(p,W+'r')
        if text:
            ET.SubElement(run,W+'t').text = text
        if image:
            ET.SubElement(run,A+'blip',{R+'embed':'rId1'})
    png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/43sAAAAASUVORK5CYII=')
    numbering = ET.Element(W+'numbering')
    abstract = ET.SubElement(numbering,W+'abstractNum',{W+'abstractNumId':'0'})
    level = ET.SubElement(abstract,W+'lvl',{W+'ilvl':'0'})
    ET.SubElement(level,W+'numFmt',{W+'val':'custom',W+'format':'0001, 0002, 0003, ...'})
    ET.SubElement(level,W+'lvlText',{W+'val':'[%1]'})
    num = ET.SubElement(numbering,W+'num',{W+'numId':'1'})
    ET.SubElement(num,W+'abstractNumId',{W+'val':'0'})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer,'w') as archive:
        archive.writestr('word/document.xml',ET.tostring(document))
        archive.writestr('word/numbering.xml',ET.tostring(numbering))
        archive.writestr('word/media/drawing.png',png)
        archive.writestr('word/_rels/document.xml.rels','<Relationships><Relationship Id="rId1" Type="test/image" Target="media/drawing.png"/></Relationships>')
    return buffer.getvalue(), png


class FamilyBoardTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        paths=patch.multiple(cfg,DATA_DIR=Path(tmp.name),DB_PATH=Path(tmp.name)/'test.db')
        paths.start()
        self.addCleanup(paths.stop)
        initialize_database()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),PatentHandler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def req(self,route,body=None,*,headers=None,**params):
        if isinstance(body,dict):
            body=json.dumps(body).encode()
        url=f'http://127.0.0.1:{self.server.server_port}'+route+'?'+urllib.parse.urlencode(params)
        request=urllib.request.Request(url,data=body,headers=headers or {})
        with urllib.request.urlopen(request) as r:
            return json.load(r) if 'json' in r.headers['Content-Type'] else r.read()

    def test_excel_preview_preserves_fields_and_reports_original_rows(self):
        route='/api/patents/excel'
        self.req('/api/patents',dict(applicationNumber='CN100',title='原名',familyNumber='25',
                                     publicationNumber='CN200A',claimCount=0))
        workbook=build_xlsx([dict(applicationNumber='CN100',title='新名'),{},dict(title='漏填申请号')],[])
        preview=self.req(route,workbook,preview=1)
        self.assertEqual((preview['added'],preview['updated']), (0,1))
        self.assertEqual(preview['items'][0]['changes'],[dict(field='专利名称',before='原名',after='新名')])
        self.assertEqual(preview['skipped'][0]['location'],'专利台账 · 第 4 行')
        self.assertEqual(self.req('/api/patents')['patents'][0]['title'],'原名')

        self.req('/api/patents',dict(applicationNumber='CN100',title='人工改名',familyNumber='25',
                                     publicationNumber='CN200A',claimCount=0))
        with self.assertRaises(urllib.error.HTTPError) as stale:
            self.req(route,workbook,headers={'X-Import-Preview':preview['token']})
        self.assertEqual(stale.exception.code,409)
        preview=self.req(route,workbook,preview=1)
        result=self.req(route,workbook,headers={'X-Import-Preview':preview['token']})
        self.assertEqual((result['updated'],len(result['skipped'])),(1,1))
        row=self.req('/api/patents')['patents'][0]
        self.assertEqual((row['title'],row['familyNumber'],row['publicationNumber'],row['claimCount']),
                         ('新名','25','CN200A',0))

        moving=build_xlsx([dict(applicationNumber='CN100',familyNumber='26')],[])
        changes=self.req(route,moving,preview=1)['items'][0]['changes']
        self.assertIn(dict(field='专利族编号',before='25',after='26'),changes)

    def test_relocating_drafts_preserves_selection_and_label_boxes(self):
        family = '/api/family'
        files = '/api/files'
        first, second = [
            self.req(family,dict(applicationNumber=number,title='组件',familyNumber='25'),action='member')['id']
            for number in ('CN-DRAFT-A','CN-DRAFT-B')
        ]
        self.req(files,numbered_word()[0],id=first,action='upload',path='一年期定稿',name='Main.docx')
        self.req(files,numbered_word()[0],id=second,action='upload',path='前案',name='旧稿.docx')
        main = '一年期定稿/Main.docx'
        prior = '前案/旧稿.docx'
        self.req(family,dict(main=main,prior=['ledger',second,prior]),id=first,action='select')
        coordinate = dict(key='100',x=0.2,y=0.3,w=0.1,h=0.1)
        with patch('patent_dashboard.web.families.image_labels', return_value={'labels':[], 'notice':''}):
            result = self.req(family,id=second,path=prior,action='word-labels',image=0)
            self.req(family,dict(coordinate,version=result['version']),id=second,path=prior,action='word-label-box',image=0)
            new_prior = self.req(files,dict(owner=dict(scope='ledger',id=first),directory='前案',name='改名旧稿.docx'),
                                 id=second,path=prior,action='relocate')['path']
            marks = self.req(family,id=first,path=new_prior,action='word-labels',image=0)['labels']
        self.assertEqual(marks,[dict(coordinate,manual=True)])
        new_main = self.req(files,dict(owner=dict(scope='ledger',id=first),directory='一年期定稿',name='main.docx'),
                            id=first,path=main,action='relocate')['path']
        selected = self.req(family,id=first,action='drafts')
        self.assertEqual(selected['main']['path'],new_main)
        self.assertEqual((selected['prior']['id'],selected['prior']['path']),(first,new_prior))
        with self.assertRaises(urllib.error.HTTPError) as protected:
            self.req(files,dict(owner=dict(scope='ledger',id=second),directory='一年期定稿',name='main.docx'),
                     id=first,path=new_main,action='relocate')
        self.assertEqual(protected.exception.code,400)
        protected.exception.close()
        self.assertEqual(self.req(family,id=first,action='drafts')['main']['path'],new_main)

    def test_relocating_folder_refuses_collision_and_self_move(self):
        files='/api/files'
        owner=self.req('/api/patents',dict(applicationNumber='CN-MOVE',title='组件'))['patent']['id']
        folder='审查/通知'
        self.req(files,b'',id=owner,action='mkdir',path='审查',name='通知')
        self.req(files,b'%PDF-1.4 sample',id=owner,action='upload',path=folder,name='通知.pdf')
        target=dict(scope='ledger',id=owner)
        with self.assertRaises(urllib.error.HTTPError) as cycle:
            self.req(files,dict(owner=target,directory=folder,name='嵌套'),id=owner,path=folder,action='relocate')
        self.assertEqual(cycle.exception.code,400)
        cycle.exception.close()
        self.req(files,b'',id=owner,action='mkdir',path='其他资料',name='通知')
        with self.assertRaises(urllib.error.HTTPError) as collision:
            self.req(files,dict(owner=target,directory='其他资料',name='通知'),id=owner,path=folder,action='relocate')
        self.assertEqual(collision.exception.code,409)
        collision.exception.close()
        self.req(files,dict(owner=target,directory='其他资料',name='已处理'),id=owner,path=folder,action='relocate')
        self.assertEqual(self.req(files,id=owner,path='其他资料/已处理/通知.pdf',action='download'),b'%PDF-1.4 sample')

    def test_cross_member_comparison_and_pdf_preview(self):
        family='/api/family'
        self.req(family,dict(number='25',name='示例',filed='',inventors='',tags='磁芯'),action='profile')
        def member(number):
            return self.req(family,{'familyNumber':'25','applicationNumber':number,'title':'部件'},action='member')['id']
        first,last=member('CN1'),member('CN2')
        before='前案/旧.docx'
        after='一年期定稿/定稿.docx'
        for i,path,data in [(first,before,word('包含磁芯。')),(last,after,word('包含线圈。'))]:
            role,name=path.split('/')
            self.req('/api/files',data,action='upload',id=i,path=role,name=name)
        self.req(family,dict(main=after,prior=['ledger',first,before]),action='select',id=last)
        diff=self.req(family,action='compare',id=last)['changes'][0]['parts']
        self.assertIn(['del','磁芯'],diff)
        self.assertIn(['ins','线圈'],diff)
        self.assertEqual(self.req(family)['families'][0]['tags'],'磁芯')
        self.req('/api/files',b'%PDF-1.7',id=last,action='upload',path='授权版',name='grant.pdf')
        self.assertEqual(self.req('/api/files',id=last,action='preview',path='授权版/grant.pdf'),b'%PDF-1.7')
        with self.assertRaises(urllib.error.HTTPError):
            self.req('/api/reader/prepare',{},id=last)


    def test_structured_word_sections_use_word_numbering_and_local_figure(self):
        source, png = numbered_word()
        record = self.req('/api/family',{'applicationNumber':'US1','title':'Core'},
                          action='member')['id']
        self.req('/api/files',source,action='upload',id=record,path='一年期定稿',name='main.docx')
        options = dict(id=record, path='一年期定稿/main.docx')
        data = self.req('/api/family',action='word-reader',**options)
        self.assertEqual([(c['number'],c['kind'],c['dependencies']) for c in data['claims']],
                         [(1,'independent',[]),(2,'dependent',[1])])
        numbered = data['description'][1]
        self.assertEqual(numbered['label'],'[0001]')
        self.assertEqual(numbered['figures'],['1','2A'])
        self.assertIn(['FIGS. 1','figure','1'],numbered['segments'])
        self.assertIn(['2A','figure','2A'],numbered['segments'])
        self.assertIn(['100','part','100'],numbered['segments'])
        self.assertIn(['Q1','part','Q1'],numbered['segments'])
        self.assertEqual(data['figures'],[{'key':'1','label':'FIG. 1','images':[0]},
                                          {'key':'2A','label':'FIG. 2A','images':[0]}])
        self.assertEqual(data['imageSizes'],[[1,1]])
        self.assertEqual(self.req('/api/family',action='word-image',image=0,**options),png)
        with self.assertRaises(urllib.error.HTTPError):
            self.req('/api/family',action='word-image',image=-1,**options)

    def test_manual_box_persists_without_ocr_and_is_tied_to_image(self):
        source, png = numbered_word()
        record = self.req('/api/family',{'applicationNumber':'US2','title':'Core'},
                          action='member')['id']
        self.req('/api/files',source,action='upload',id=record,path='一年期定稿',name='main.docx')
        options = dict(id=record,path='一年期定稿/main.docx',image=0)
        with patch('patent_dashboard.web.families.image_labels',return_value={'labels':[],'notice':'OCR unavailable'}):
            before = self.req('/api/family',action='word-labels',**options)
        box = {'version':before['version'],'key':'Q1','x':0.2,'y':0.3,'w':0.1,'h':0.1}
        created = self.req('/api/family',box,action='word-label-box',**options)['label']
        self.assertEqual(created,{'key':'Q1','x':0.2,'y':0.3,'w':0.1,'h':0.1,'manual':True})
        with patch('patent_dashboard.web.families.image_labels',return_value={'labels':[],'notice':'OCR unavailable'}):
            saved = self.req('/api/family',action='word-labels',**options)
        self.assertEqual(saved['labels'],[created])
        for invalid in [{'x':0.99},{'version':'stale'},{'key':'Q999'}]:
            with self.assertRaises(urllib.error.HTTPError):
                self.req('/api/family',{**box,**invalid},action='word-label-box',**options)
        updated = self.req('/api/family',{**box,'x':0.4},action='word-label-box',**options)['label']
        with patch('patent_dashboard.web.families.image_labels',return_value={'labels':[],'notice':'OCR unavailable'}):
            self.assertEqual(self.req('/api/family',action='word-labels',**options)['labels'],[updated])
        self.assertEqual(self.req('/api/family',action='word-image',**options),png)

    def test_automatic_word_box_without_tesseract(self):
        source, _ = numbered_word()
        record = self.req('/api/family',{'applicationNumber':'US3','title':'Core'},
                          action='member')['id']
        self.req('/api/files',source,action='upload',id=record,path='一年期定稿',name='main.docx')
        predicted = {'key':'Q1','x':0.2,'y':0.05,'w':0.1,'h':0.1,'confidence':99.2}
        with (patch('patent_dashboard.reading.manuscript.word_model_labels',return_value=[predicted]) as model,
              patch('patent_dashboard.reading.manuscript.ocr_command',return_value=[])):
            result = self.req('/api/family',id=record,path='一年期定稿/main.docx',image=0,action='word-labels')
        model.assert_called_once()
        self.assertEqual(result['labels'],[predicted])
        self.assertEqual(result['notice'],'')


    def test_family_assets_include_legacy_files_and_scoped_fees(self):
        family='/api/family'
        files='/api/files'
        def member(number, group):
            return self.req(family,{'familyNumber':group,'applicationNumber':number,'title':number},
                            action='member')['id']
        cn=member('CN100','25')
        us=member('US200','25')
        other=member('CN300','26')
        pdf=b'%PDF-1.7'
        self.req(files,pdf,family='25',path='公开版',action='upload',name='shared.pdf')
        self.req(files,pdf,id=us,path='公开版',action='mkdir',name='旧档')
        self.req(files,pdf,id=us,path='公开版/旧档',action='upload',name='legacy.pdf')
        self.req(files,pdf,id=other,path='公开版',action='upload',name='other.pdf')
        assets=self.req(family,family='25',section='公开版',action='attachments')['items']
        self.assertEqual([a['name'] for a in assets],['shared.pdf','legacy.pdf'])
        self.assertEqual(assets[0]['family'],'25')
        self.assertEqual((assets[1]['member'],assets[1]['path']),('US200','公开版/旧档/legacy.pdf'))
        self.assertEqual(self.req(files,family='25',path='公开版/shared.pdf',action='preview'),pdf)
        search=self.req(files,action='catalog',q='shared.pdf')['items']
        self.assertEqual([(f['family'],f['path']) for f in search],[('25','公开版/shared.pdf')])
        self.assertEqual([f['name'] for f in self.req(files,family='25')['items']],['公开版','授权版','年费'])
        with self.assertRaises(urllib.error.HTTPError):
            self.req(files,family='26',path='公开版/shared.pdf',action='preview')

        for patent in (cn,us,other):
            self.req('/api/fees',{'patentId':patent,'feeType':'年费','dueDate':'2027-03-01'})
        self.assertEqual([row['patentId'] for row in self.req('/api/fees',family='25')['fees']],[cn,us])
        self.req(family,{'family':'26'},action='move',id=us)
        self.assertEqual([row['patentId'] for row in self.req('/api/fees',family='25')['fees']],[cn])
        self.assertEqual([a['name'] for a in self.req(family,family='25',section='公开版',action='attachments')['items']],
                         ['shared.pdf'])

    def test_rename_family_preserves_shared_files_members_and_fees(self):
        family, files = '/api/family','/api/files'
        asset = b'%PDF-1.7'
        member = self.req(family,dict(applicationNumber='CN100',title='原案',familyNumber='25'),action='member')['id']
        self.req(family,dict(applicationNumber='CN200',title='另一家族',familyNumber='26'),action='member')
        self.req(files,word('前案正文'),id=member,path='前案',action='upload',name='前案.docx')
        self.req(files,asset,family='25',path='公开版',action='upload',name='公开版.pdf')
        self.req(files,{},family='25',path='年费',action='mkdir',name='2027')
        self.req(files,asset,family='25',path='年费/2027',action='upload',name='收据.pdf')
        saved = self.req('/api/fees',dict(patentId=member,feeType='年费',status='已缴费'))['id']
        profile = dict(previousNumber='25',name='更正家族',filed='',inventors='',tags='样例')
        with self.assertRaises(urllib.error.HTTPError):
            self.req(family,dict(profile,number='26'),action='profile')
        self.req(family,dict(profile,number='25A'),action='profile')
        with self.assertRaises(urllib.error.HTTPError):
            self.req(files,family='25',path='年费/2027/收据.pdf',action='preview')
        self.assertEqual(self.req(files,family='25A',path='年费/2027/收据.pdf',action='preview'),asset)
        inventory=self.req(family,family='25A',action='inventory')['items']
        self.assertEqual([(f['type'],f['name']) for f in inventory],
                         [('前案','前案.docx'),('公开版','公开版.pdf'),('年费','收据.pdf')])
        self.assertEqual(self.req('/api/fees',family='25A')['fees'][0]['id'],saved)
        tree=self.req(files,family='25A',path='年费')['items']
        self.assertEqual([entry['path'] for entry in tree],['年费/2027'])
        self.assertEqual(self.req(files,action='catalog',q='收据',within='26')['items'],[])
        self.assertEqual(self.req(files,action='catalog',q='收据',within='25A')['items'][0]['family'],'25A')

        # Reusing a retired number cannot expose the renamed family's attachments.
        self.req(family,dict(number='25',name='另一家族',filed='',inventors='',tags='',create=True),action='profile')
        self.assertEqual(self.req(files,family='25',path='公开版')['items'],[])
        self.req(files,asset,family='25',path='公开版',action='upload',name='新公开版.pdf')
        self.assertEqual([f['name'] for f in self.req(files,family='25A',path='公开版')['items']],['公开版.pdf'])
