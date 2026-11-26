"""Real HTTP lifecycle with absent STATE and synthetic fresh nine-page inputs."""
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request,build_opener,ProxyHandler
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import start
from util import RELEASE
from autonomy.activity import register
from autonomy.common import atomic,digest
from autonomy.pipeline import initialize,analyse


def pdf_bytes():
    from PIL import Image
    out=io.BytesIO();Image.new('RGB',(32,32),'white').save(out,format='PDF')
    return out.getvalue()


class LocalHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.state=Path(self.tmp.name)/'first-install/zustand'
        self.assertFalse(self.state.exists(),'Cold-start regression requires an absent STATE')
        self.children=[];original_popen=subprocess.Popen
        def tracked(*args,**kwargs):
            child=original_popen(*args,**kwargs);self.children.append(child);return child
        try:
            with patch.object(start,'STATE',self.state),patch.object(start,'BIND','127.0.0.1'),patch.object(start.subprocess,'Popen',side_effect=tracked):
                self.url=start.preview()
        except BaseException:
            self.stop_children();self.tmp.cleanup();raise
        self.opener=build_opener(ProxyHandler({}))
    def stop_children(self):
        for child in self.children:
            if child.poll() is None:child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill();child.wait(timeout=5)
    def tearDown(self):
        self.stop_children();self.tmp.cleanup()
    def get(self,name):return self.request(name)
    def request(self,name,data=None,headers=None):
        request=Request(self.url+name,data=data,headers=headers or {})
        try:
            with self.opener.open(request,timeout=30) as response:
                return response.status,response.read(),dict(response.headers)
        except HTTPError as response:
            return response.code,response.read(),dict(response.headers)
    def assert_archive(self,data):
        z=zipfile.ZipFile(io.BytesIO(data));self.addCleanup(z.close)
        self.assertIsNone(z.testzip());manifest=json.loads(z.read('manifest.json'))
        self.assertEqual(manifest['version'],'0.6.0');self.assertEqual(manifest['release'],RELEASE)
        self.assertEqual(set(manifest['files']),set(z.namelist())-{'manifest.json'})
        for name,item in manifest['files'].items():
            raw=z.read(name);self.assertEqual(digest(raw),item['sha256'],name);self.assertEqual(len(raw),item['bytes'],name)
        return z
    def test_missing_state_cold_start_health_fallback_and_reopening(self):
        self.assertTrue(self.state.is_dir());self.assertTrue((self.state/'server.log').is_file())
        status,raw,headers=self.get('health');self.assertEqual(status,200)
        health=json.loads(raw);self.assertEqual({k:health[k] for k in ('version','ready')},{'version':RELEASE,'ready':True});self.assertRegex(health['code'],r'^[0-9a-f]{16}$')
        self.assertEqual(headers['Cache-Control'],'no-store')
        status,raw,_=self.get('');self.assertEqual(status,200);html=raw.decode()
        self.assertIn(RELEASE,html);self.assertNotIn('@RELEASE@',html);self.assertRegex(html,r'(Neun|neun|9)')
        for retailer in ('PENNY','REWE','EDEKA'):self.assertIn(retailer,html)
        self.assertIn('upload-source',html)
        plan=json.loads(self.get('quellenplan.json')[1]);self.assertEqual(len(plan['pages']),9)
        self.assertFalse((self.state/'analysis.json').exists());self.assertEqual(self.get('analysis.json')[0],404)
        with patch.object(start,'STATE',self.state),patch.object(start,'BIND','127.0.0.1'):
            self.assertEqual(start.preview(),self.url)
        self.assertEqual(len(self.children),1,'Reopening must reuse the preview process')
    def test_status_reports_waiting_live_progress_and_a_dead_worker(self):
        self.assertEqual(json.loads(self.get('status.json')[1])['version'],'0.6.0')
        register(self.state,'client')
        atomic(self.state/'status.json',{'state':'waiting_for_sources','text':'Originale fehlen','details':{'missing_sources':[{'retailer':'TEST'}]}})
        current=json.loads(self.get('status.json')[1]);self.assertEqual(current['state'],'waiting_for_sources');self.assertTrue(current['active'])
        atomic(self.state/'status.json',{'state':'running','text':'OCR-Test','done':3,'total':9})
        current=json.loads(self.get('status.json')[1]);self.assertEqual(current['progress'],{'done':3,'total':9})
        (self.state/'process-client.json').unlink()
        self.assertEqual(json.loads(self.get('status.json')[1])['state'],'interrupted')
    def test_raw_pdf_and_zip_uploads_are_saved_and_signal_a_retry(self):
        pdf=pdf_bytes();out=io.BytesIO()
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:z.writestr('originalprospekt.pdf',pdf)
        for raw,suffix in ((pdf,'.pdf'),(out.getvalue(),'.zip')):
            signal=self.state/'sources-changed';signal.unlink(missing_ok=True)
            code,body,_=self.request('upload-source',raw,{'Content-Type':'application/octet-stream','X-File-Name':'PENNY%20Prospekt'+suffix})
            self.assertEqual(code,200,body);self.assertEqual(json.loads(body),{'saved':True})
            path=self.state/'uploads'/('quelle-'+digest(raw)[:24]+suffix)
            self.assertEqual(path.read_bytes(),raw);self.assertTrue(signal.is_file())
            meta=json.loads(path.with_suffix('.meta.json').read_text())
            self.assertEqual(meta,{'original_name':'PENNY Prospekt'+suffix,'sha256':digest(raw)})
            before=set((self.state/'uploads').iterdir())
            self.assertEqual(self.request('upload-source',raw)[0],200)
            self.assertEqual(set((self.state/'uploads').iterdir()),before,'Identical uploads must be deduplicated')
    def test_empty_wrong_format_and_oversized_uploads_are_rejected(self):
        self.assertEqual(self.request('upload-source',b'')[0],400)
        self.assertEqual(self.request('upload-source',b'not a PDF or ZIP')[0],400)
        self.assertEqual(self.request('upload-source',b'',{'Content-Length':str(256*1024**2+1)})[0],400)
        self.assertFalse((self.state/'sources-changed').exists())
        self.assertEqual(self.request('unknown-upload',b'%PDF-1.4')[0],404)
    def test_diagnosis_download_works_before_any_source_is_available(self):
        code,raw,headers=self.get('download.zip');self.assertEqual(code,200,raw[:200])
        self.assertIn(RELEASE,headers['Content-Disposition']);z=self.assert_archive(raw)
        self.assertIn('software/testplan.json',z.namelist());self.assertNotIn('analysis.json',z.namelist())
        self.assertFalse(any(name.startswith('recorded056/') for name in z.namelist()))
    def test_fresh_nine_page_report_images_csv_and_diagnosis(self):
        from PIL import Image,ImageDraw
        work=self.state/'work';(work/'inputs').mkdir(parents=True);(work/'seed').mkdir()
        pages=[];base=[]
        for index in range(1,10):
            image=Image.new('RGB',(1000,1000),'white');draw=ImageDraw.Draw(image)
            draw.text((50,100),'Generic product '+str(index)+' je 500 g',fill='black');draw.text((300,400),'1.99',fill='black')
            path=work/'inputs'/f'seite-{index}.jpg';image.save(path);sha=digest(path.read_bytes())
            description={'id':f's{index}-d','box':[50,100,300,180],'text':'Generic product family je 500 g','ad_strength':3,'quantities':[],'unit_prices':[],'reading_rows':[],'text_ids':[]}
            pages.append({'id':'s'+str(index),'image':sha,'width':1000,'height':1000,'retailer':'TEST','printed_page':index,'objects':[],'prices':[],'descriptions':[description],'container_candidates':[]})
            base.append({'sha256':sha,'text_height':20,'lines':[{'id':'amount','text':'1.99','box':[300,400,400,500],'score':.99,'engine':'ppocr'}]})
        atomic(work/'seed/observations.json',{'version':'fresh','pages':pages})
        atomic(work/'seed/baseline.json',{'pages':base});atomic(work/'testplan.json',{'models':{}})
        initialize(work,self.state);report=analyse(work,self.state)
        self.assertEqual(len(report['pages']),9)
        code,raw,_=self.get('analysis.json');self.assertEqual(code,200);self.assertEqual(len(json.loads(raw)['pages']),9)
        html=self.get('')[1].decode();self.assertIn(RELEASE,html);self.assertNotIn('@RELEASE@',html);self.assertIn('evidence_graph',html)
        for index in (7,8,9):
            code,raw,headers=self.get(f'input/seite-{index}.jpg');self.assertEqual(code,200)
            self.assertEqual(raw,(work/'inputs'/f'seite-{index}.jpg').read_bytes());self.assertTrue(headers['Content-Type'].startswith('image/jpeg'))
        csv_response=self.get('preisuebersicht.csv');self.assertEqual(csv_response[0],200)
        rows=list(csv.DictReader(io.StringIO(csv_response[1].decode('utf-8-sig')),delimiter=';'))
        self.assertEqual({row['PDF-Seite'] for row in rows},{str(i) for i in range(1,10)})
        code,raw,_=self.get('download.zip');self.assertEqual(code,200);z=self.assert_archive(raw)
        self.assertEqual(len(json.loads(z.read('analysis.json'))['pages']),9)
        for index in range(1,10):self.assertIn(f'input/seite-{index}.jpg',z.namelist())
        self.assertIn('seed/observations.json',z.namelist());self.assertIn('work/testplan.json',z.namelist())
        self.assertIn('software/testplan.json',z.namelist());self.assertIn('preisuebersicht.csv',z.namelist())
