"""Real CPython venv and Windows handles, isolated from the user's pip cache."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

try:
    from scripts import pip_care, cleanup_windows
except ImportError:
    pip_care = None


@unittest.skipUnless(os.name == 'nt', 'Windows venv and handle checks')
class PipCareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='liubai-pip-venv-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name).resolve()
        cls.venv = cls.root/'venv'
        from scripts import cache_inventory
        from scripts.pip_env import registered_bases
        bases=[]
        for base in sorted(registered_bases()):
            try:
                cache_inventory.checked_info(base/'python.exe')
                if (base/'Lib'/'ensurepip').is_dir():
                    bases.append(base/'python.exe')
            except (OSError,ValueError):
                pass
        if not bases:
            raise unittest.SkipTest('未安装受支持的标准 CPython')
        subprocess.run([str(bases[0]),'-I','-m','venv',str(cls.venv)],check=True,capture_output=True)
        cls.python = cls.venv/'Scripts'/'python.exe'

    def setUp(self):
        self.assertIsNotNone(pip_care, '缺少受信任虚拟环境的 wheel 分组试点')
        local = Path(tempfile.mkdtemp(dir=self.root,prefix='cache-profile-'))
        self.cache = local/'pip'/'Cache'
        self.addCleanup(patch.stopall)
        patch.object(cleanup_windows,'local_app_data',return_value=local).start()
        patch.dict(os.environ,{'PIP_CONFIG_FILE':os.devnull,'PIP_CACHE_DIR':str(self.cache)}).start()

    def wheel(self, distribution, version, source=None):
        source=source or f'https://files.pythonhosted.org/packages/source/d/{distribution}-{version}.tar.gz'
        token = hashlib.sha224((distribution+version).encode()).hexdigest()
        bucket = self.cache/'wheels'/token[:2]/token[2:4]/token[4:6]/token[6:]
        bucket.mkdir(parents=True,exist_ok=True)
        name = f'{distribution}-{version}-py3-none-any.whl'
        path = bucket/name
        with ZipFile(path,'w') as z:
            meta = f'{distribution}-{version}.dist-info/'
            z.writestr(meta+'METADATA',f'Metadata-Version: 2.1\nName: {distribution}\nVersion: {version}\n')
            z.writestr(meta+'WHEEL','Wheel-Version: 1.0\nTag: py3-none-any\n')
        (bucket/'origin.json').write_text(json.dumps({'url':source,'archive_info':{'hashes':{'sha256':'ab'*32}}}))
        return path

    def test_real_venv_matches_pip_cli_and_group_execution_preserves_other_cache(self):
        a,b = self.wheel('demo_pkg','1.0'),self.wheel('demo_pkg','2.0')
        other = self.wheel('demo_pkg_tools','1.0')
        http = self.cache/'http-v2'/'private.body'
        http.parent.mkdir(); http.write_bytes(b'keep')
        listing = pip_care.list_packages(str(self.python))
        official = subprocess.check_output([str(self.python),'-I','-m','pip','cache','dir'],text=True).strip()
        self.assertEqual(Path(official),Path(listing['cache']))
        self.assertEqual(next(x['logicalBytes'] for x in listing['http'] if Path(x['path'])==http.parent),4)
        official_files = subprocess.check_output([str(self.python),'-I','-m','pip','cache','list','demo_pkg','--format=abspath'],text=True).splitlines()
        plan = pip_care.preview(str(self.python),'Demo.Pkg')
        self.assertEqual({Path(x['path']) for x in plan['files']},{Path(x) for x in official_files})
        self.assertEqual(plan['count'],2)
        with patch.object(pip_care,'terminal_confirm',return_value=True):
            receipt = pip_care.execute(plan['planId'])
        self.assertEqual(receipt['deleted'],2)
        self.assertFalse(a.exists() or b.exists())
        self.assertTrue(other.exists() and http.exists() and (a.parent/'origin.json').exists())
        self.assertTrue(Path(receipt['receipt']).is_file())
        journal=[json.loads(line) for line in Path(receipt['journal']).read_text(encoding='utf-8').splitlines()]
        self.assertEqual([row['status'] for row in journal],['attempting','deleted','attempting','deleted'])

    def test_any_new_variant_invalidates_the_entire_package(self):
        a=self.wheel('demo','1.0')
        plan=pip_care.preview(str(self.python),'demo')
        b=self.wheel('demo','2.0')
        with patch.object(pip_care,'terminal_confirm',return_value=True):
            result=pip_care.execute(plan['planId'])
        self.assertEqual(result['deleted'],0)
        self.assertTrue(a.exists() and b.exists())

    def test_changed_environment_private_origin_hardlink_and_nonterminal_are_protected(self):
        a=self.wheel('demo','1.0')
        plan=pip_care.preview(str(self.python),'demo')
        with patch.object(sys.stdin,'isatty',return_value=False),self.assertRaisesRegex(ValueError,'终端'):
            pip_care.execute(plan['planId'])
        with patch.dict(os.environ,{'PIP_CACHE_DIR':str(self.venv/'.pip-cache')}),patch.object(pip_care,'terminal_confirm',return_value=True):
            self.assertEqual(pip_care.execute(plan['planId'])['deleted'],0)
        self.assertTrue(a.exists())
        self.wheel('demo','2.0','file:///private/project.zip')
        self.assertNotEqual(pip_care.preview(str(self.python),'demo')['status'],'awaiting-user')
        b=self.wheel('linked','1.0'); os.link(b,self.cache/'outside.txt')
        self.assertNotEqual(pip_care.preview(str(self.python),'linked')['status'],'awaiting-user')
        with self.assertRaises(ValueError):
            pip_care.preview(str(self.python),'demo*')
        with self.assertRaises((OSError,ValueError)):
            pip_care.list_packages(str(Path(sys.executable)))

    def test_menu_refuses_redirected_input_and_persistence_failure_retains_real_result(self):
        with patch.object(sys.stdin,'isatty',return_value=False):
            self.assertEqual(pip_care.main(['menu']),1)
        a=self.wheel('persist','1.0')
        plan=pip_care.preview(str(self.python),'persist')
        with patch.object(pip_care,'terminal_confirm',return_value=True), \
                patch.object(pip_care.care_state,'record_event',side_effect=OSError('synthetic history unavailable')):
            result=pip_care.execute(plan['planId'])
        self.assertEqual(result['deleted'],1)
        self.assertFalse(a.exists())
        self.assertTrue(Path(result['receipt']).is_file())
        self.assertTrue(result['warnings'])

    def test_ignore_persisted_after_review_blocks_all_package_variants(self):
        a=self.wheel('ignore','1.0'); b=self.wheel('ignore','2.0')
        plan=pip_care.preview(str(self.python),'ignore')
        pip_care.care_state.add_ignore(path=str(a.parent))
        with patch.object(pip_care,'terminal_confirm',return_value=True):
            result=pip_care.execute(plan['planId'])
        self.assertEqual(result['deleted'],0)
        self.assertTrue(a.exists() and b.exists())
        self.assertTrue(any('忽略' in r['reason'] for r in result['items']))
