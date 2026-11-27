"""Exercise the shipped copy block's install() with an actual cold web start.

Only its AST prefix before the outer try is executed. The root check, upload
loop and client/SSH launcher are deliberately excluded; the real installer,
manifest verification, start.preview and child HTTP server remain unchanged.
"""
import ast
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from util import RELEASE  # noqa: E402

CHILD=r'''
import ast,hashlib,json,subprocess,sys
from pathlib import Path
from unittest.mock import patch
from urllib.request import build_opener,ProxyHandler
root=Path(sys.argv[1]);sys.path.insert(0,str(root))
from build import BOOTSTRAP
lines=BOOTSTRAP.splitlines()
start=next(i for i,line in enumerate(lines) if '<<' in line and 'python3' in line)
import re
marker=re.search(r"<<\s*['\"]?([A-Za-z0-9_]+)",lines[start]).group(1)
end=next(i for i in range(start+1,len(lines)) if lines[i].strip()==marker)
import re as _re
RELEASE=_re.search(r"^RELEASE='([^']+)'",(root/'util.py').read_text(),_re.M).group(1)  # util nicht importieren: install() lädt die eigene
source='\n'.join(lines[start+1:end]).replace('@RELEASE@',RELEASE);tree=ast.parse(source)
prefix=[]
for node in tree.body:
 if isinstance(node,ast.Try):break
 prefix.append(node)
assert any(isinstance(n,ast.FunctionDef) and n.name=='install' for n in prefix)
namespace={};exec(compile(ast.Module(body=prefix,type_ignores=[]),'shipped-bootstrap-prefix','exec'),namespace)
raw=Path(sys.argv[2]).read_bytes();namespace['SHA']=sys.argv[3];namespace['BASE']=Path(sys.argv[4])
state=Path(__import__('os').environ['AF060_STATE']);assert not state.exists()
children=[];spawn=subprocess.Popen

def track(*args,**kwargs):
 child=spawn(*args,**kwargs);children.append(child);return child

try:
 with patch.object(subprocess,'Popen',side_effect=track):
  if sys.argv[5]!='ok':
   try:namespace['install'](raw)
   except ValueError as exc:
    assert not children
    print(json.dumps({'rejected':str(exc),'state_exists':state.exists()}))
   else:raise AssertionError('Malformed archive was accepted')
  else:
   target,url=namespace['install'](raw)
   assert state.is_dir() and (state/'server.log').is_file()
   assert target==namespace['BASE']/(RELEASE+'-'+namespace['SHA'][:10])
   assert (target/'manifest.json').is_file()
   opener=build_opener(ProxyHandler({}))
   with opener.open(url+'health',timeout=3) as response:
    health=json.load(response);assert response.status==200 and health['version']==RELEASE
   with opener.open(url,timeout=3) as response:
    html=response.read().decode();assert response.status==200 and RELEASE in html and '@RELEASE@' not in html
   target2,url2=namespace['install'](raw)
   assert target2==target and url2==url and len(children)==1
   print(json.dumps({'health':health,'server_log_exists':True,'state_created':True,'children':len(children),'reopened_same_server':True}))
finally:
 for child in children:
  if child.poll() is None:child.terminate()
  try:child.wait(timeout=5)
  except subprocess.TimeoutExpired:child.kill();child.wait(timeout=5)
'''


def small_release():
    files={str(p.relative_to(ROOT)):p.read_bytes() for p in ROOT.rglob('*.py')
           if 'tests' not in p.relative_to(ROOT).parts and '__pycache__' not in p.parts}
    files['testplan.json']=json.dumps({'version':'0.6.0','models':{},'pages':[]}).encode()
    files['quellenplan.json']=(ROOT/'quellenplan.json').read_bytes()
    manifest={'version':RELEASE,'files':{n:{'sha256':hashlib.sha256(b).hexdigest(),'bytes':len(b)} for n,b in files.items()}}
    files['manifest.json']=json.dumps(manifest).encode()
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,data in files.items():archive.writestr(name,data)
    return buffer.getvalue()


class ShippedBootstrap(unittest.TestCase):
    def run_install(self,raw,expect='ok',sha=None):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder)/'project';base.mkdir();archive=Path(folder)/'release.zip';archive.write_bytes(raw)
            state=Path(folder)/'missing-parent/zustand';self.assertFalse(state.exists())
            environment=dict(os.environ,AF060_STATE=str(state),AF060_BIND='127.0.0.1')
            process=subprocess.run([sys.executable,'-I','-B','-c',CHILD,str(ROOT),str(archive),sha or hashlib.sha256(raw).hexdigest(),str(base),expect],
                                   capture_output=True,text=True,env=environment,timeout=30)
            self.assertEqual(process.returncode,0,process.stdout+'\n'+process.stderr)
            return json.loads(process.stdout.strip())
    def test_actual_copy_block_installs_with_absent_state_and_starts_real_preview(self):
        result=self.run_install(small_release())
        self.assertTrue(result['state_created']);self.assertTrue(result['server_log_exists'])
        self.assertEqual({k:result['health'][k] for k in ('version','ready')},{'version':RELEASE,'ready':True})
        self.assertTrue(result['reopened_same_server']);self.assertEqual(result['children'],1)
    def test_wrong_release_sha_is_rejected_before_extraction(self):
        result=self.run_install(small_release(),'reject',sha='0'*64)
        self.assertIn('auswählen',result['rejected']);self.assertFalse(result['state_exists'])
    def test_traversal_archive_is_rejected(self):
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:archive.writestr('../outside.py','should never be installed')
        result=self.run_install(data.getvalue(),'reject');self.assertIn('Paketpfad',result['rejected'])
        self.assertFalse(result['state_exists'])
    def test_duplicate_archive_names_are_rejected(self):
        data=io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',UserWarning)
            with zipfile.ZipFile(data,'w') as archive:
                archive.writestr('same.py','a');archive.writestr('same.py','b')
        result=self.run_install(data.getvalue(),'reject');self.assertIn('Ungültiges Paket',result['rejected'])
        self.assertFalse(result['state_exists'])


class DeliveredJavaScript(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'),'Node is unavailable for JavaScript syntax verification')
    def test_evaluated_python_html_strings_have_valid_javascript(self):
        # literal_eval is intentional: a non-raw Python string can turn a JS
        # backslash-n into a literal newline and invalidate a delivered script.
        for filename,variable in [('core/server.py','PENDING'),('autonomy/ui.py','HTML')]:
            tree=ast.parse((ROOT/filename).read_text())
            assignment=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id==variable for t in n.targets))
            html=ast.literal_eval(assignment.value)
            scripts=[body for attrs,body in re.findall(r'<script\b([^>]*)>(.*?)</script>',html,re.I|re.S)
                     if not re.search(r'type\s*=\s*[\'\"]application/json',attrs,re.I)]
            self.assertTrue(scripts,filename)
            for index,script in enumerate(scripts):
                with self.subTest(file=filename,script=index):
                    result=subprocess.run([shutil.which('node'),'--check','-'],input=script,text=True,capture_output=True,timeout=15)
                    self.assertEqual(result.returncode,0,result.stderr)
