"""Resolve an explicitly selected Windows CPython venv. Never import or run its code."""
import configparser
import base64
import csv
from email.parser import BytesParser
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import time
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from . import cache_inventory as cfg, cleanup_windows as win
from .care_fs import directory_access, ordinary, windows_folders


def local(path, handles):
    path = Path(path)
    if (not cfg.local_path(str(path)) or '..' in path.parts or handles.drive_type(path.anchor) != 3):
        raise ValueError('仅支持可核验的本地固定磁盘路径')
    return path


def file_data(handles,path,limit):
    with directory_access(local(path,handles).parent,handles):
        return handles.read_private(path,limit)


def identity(info):
    return [str(info.st_dev),str(info.st_ino),info.st_size,info.st_mtime_ns,info.st_ctime_ns]


def registered_bases():
    import winreg
    bases = {Path(sys.base_prefix)}
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive,r'Software\Python\PythonCore',0,winreg.KEY_READ|view) as root:
                    for i in range(min(64,winreg.QueryInfoKey(root)[0])):
                        version = winreg.EnumKey(root,i)
                        if re.fullmatch(r'3\.\d{1,2}(?:-(?:32|64|arm64))?',version,re.I):
                            try:
                                with winreg.OpenKey(root,version+r'\InstallPath') as key:
                                    value = winreg.QueryValueEx(key,'')[0]
                                    if isinstance(value,str) and cfg.local_path(value):
                                        bases.add(Path(value))
                            except OSError:
                                pass
            except OSError:
                continue
    return bases


def package_name(name):
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,126}[A-Za-z0-9])?',name):
        raise ValueError('请选择一个完整包名，通配符、路径和版本条件不受支持')
    return re.sub(r'[-_.]+','-',name).lower()


def cache_directory(venv, handles):
    known = windows_folders({'home','roaming','programdata'})
    default = win.local_app_data()/'pip'/'Cache'
    user = known['home']
    if not user or not known['roaming'] or not known['programdata']:
        raise ValueError('无法核验 pip 配置来源')
    site = venv/'pip.ini'
    user_files = [user/'pip'/'pip.ini',known['roaming']/'pip'/'pip.ini']
    global_file = known['programdata']/'pip'/'pip.ini'
    override = os.environ.get('PIP_CONFIG_FILE')
    files = [global_file,*user_files,site]
    if override:
        if os.path.normcase(override)==os.path.normcase(os.devnull):
            files=[]
        else:
            selected=local(override,handles)
            if selected not in files:
                raise ValueError('pip 使用自定义配置文件，无法核验该文件的用途')
            try:
                cfg.checked_info(selected)
                files=[global_file,site,selected]
            except FileNotFoundError:
                pass
    settings = {}
    evidence = []
    for path in files:
        try:
            data=file_data(handles,path,256*1024)
        except FileNotFoundError:
            continue
        parser=configparser.RawConfigParser()
        try:
            parser.read_string(data.decode('utf-8-sig'))
        except (UnicodeError,configparser.Error) as exc:
            raise ValueError('pip 配置文件无法完整解析') from exc
        for section in ('global','cache'):
            for setting in ('cache-dir','no-cache-dir'):
                if parser.has_option(section,setting):
                    settings[(section,setting)]=parser.get(section,setting)
        evidence.append((str(path),hashlib.sha256(data).hexdigest()))
    if os.environ.get('PIP_NO_CACHE_DIR') or any(k[1]=='no-cache-dir' for k in settings):
        raise ValueError('此环境的 pip 缓存已禁用或配置需要人工核对')
    cache = (os.environ.get('PIP_CACHE_DIR') or settings.get(('cache','cache-dir')) or
             settings.get(('global','cache-dir')) or str(default))
    cache = local(cache,handles)
    if cache not in {default,venv/'.pip-cache',venv/'pip-cache'}:
        raise ValueError('此 pip 缓存使用其他自定义位置，已保留。支持标准用户缓存或所选 venv 内的独立 pip-cache 目录')
    try:
        cfg.checked_info(cache)
    except FileNotFoundError:
        pass
    return cache,evidence


def environment(python):
    handles=win.WindowsHandles()
    exe=local(python,handles)
    if exe.name.casefold()!='python.exe' or exe.parent.name.casefold()!='scripts':
        raise ValueError('请选择已安装虚拟环境 Scripts 目录内的 python.exe')
    venv=exe.parents[1]
    conf=file_data(handles,venv/'pyvenv.cfg',64*1024)
    settings=dict((k.strip().lower(),v.strip()) for line in conf.decode('utf-8-sig').splitlines()
                  if '=' in line for k,v in [line.split('=',1)])
    base=local(settings.get('home',''),handles)
    if base not in registered_bases() or settings.get('include-system-site-packages','').lower()!='false':
        raise ValueError('该环境未关联已安装的独立 CPython，或共享外部 site-packages')
    launcher=file_data(handles,exe,4*1024*1024)
    matched=False
    for name in ('venvlauncher.exe','python.exe'):
        try:
            reference=file_data(handles,base/'Lib'/'venv'/'scripts'/'nt'/name,4*1024*1024)
        except FileNotFoundError:
            continue
        if reference==launcher and reference.startswith(b'MZ'):
            matched=True
            break
    if not matched:
        raise ValueError('虚拟环境启动器与该 CPython 的标准 venv 模板不匹配')
    site=venv/'Lib'/'site-packages'
    init=file_data(handles,site/'pip'/'__init__.py',128*1024)
    match=re.search(rb'''(?m)^__version__\s*=\s*["']([0-9]+(?:\.[0-9]+){1,3})["']''',init)
    if not match or not 21<=int(match[1].split(b'.')[0])<=26:
        raise ValueError('已选虚拟环境没有适配的正式版 pip 21–26')
    version=match[1].decode('ascii')
    distribution=site/('pip-'+version+'.dist-info')
    metadata=file_data(handles,distribution/'METADATA',512*1024)
    met=BytesParser().parsebytes(metadata,headersonly=True)
    if met.get('Name','').lower()!='pip' or met.get('Version')!=version:
        raise ValueError('虚拟环境中安装的 pip 版本与发行元数据不符')
    record=file_data(handles,distribution/'RECORD',1024*1024)
    digests={}
    for entry in csv.reader(io.StringIO(record.decode('utf-8'))):
        if len(entry)==3:
            digests[entry[0]]=entry[1]
    for relative in ('pip/__init__.py','pip/_internal/commands/cache.py','pip/_internal/configuration.py'):
        data=init if relative=='pip/__init__.py' else file_data(handles,site/relative,256*1024)
        actual=base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode('ascii')
        if digests.get(relative)!='sha256='+actual:
            raise ValueError('所选环境的 pip 配置或缓存命令与已安装的发行记录不一致')
    cache,evidence=cache_directory(venv,handles)
    stamp={'python':str(exe),'base':str(base),'pipVersion':version,'cache':str(cache),
           'pythonIdentity':identity(cfg.checked_info(exe)),'configIdentity':identity(cfg.checked_info(venv/'pyvenv.cfg')),
           'venvConfig':hashlib.sha256(conf).hexdigest(),'launcher':hashlib.sha256(launcher).hexdigest(),
           'basePythonIdentity':identity(cfg.checked_info(base/'python.exe')),
           'pipMetadata':hashlib.sha256(init+metadata+record).hexdigest(),'configFiles':evidence}
    return stamp,cache


def public_origin(handles,path,filename):
    raw=file_data(handles,path,64*1024)
    origin=json.loads(raw)
    if not isinstance(origin,dict):
        raise ValueError('wheel 来源未知')
    url=urlsplit(origin.get('url',''))
    info=origin.get('archive_info',{})
    hashes=info.get('hashes',{}) if isinstance(info,dict) else {}
    if (url.scheme!='https' or url.netloc!='files.pythonhosted.org' or not url.path.startswith('/packages/')
            or url.query or url.fragment or not isinstance(hashes,dict)
            or not re.fullmatch('[0-9a-fA-F]{64}',str(hashes.get('sha256','')))):
        raise ValueError('保留私有、本地构建或来源无法核验的 wheel')
    source=unquote(url.path.rsplit('/',1)[-1])
    parsed=re.fullmatch(r'(.+)-([A-Za-z0-9_.+!]+)\.(?:tar\.(?:gz|bz2|xz)|zip)',source,re.I)
    parts=filename[:-4].split('-')
    if not parsed or len(parts)<5 or package_name(parsed[1])!=package_name(parts[0]) or parsed[2]!=parts[1]:
        raise ValueError('公开来源记录与包名或版本不匹配')
    return hashlib.sha256(raw).hexdigest()


def wheel_metadata(handles,path,parts):
    name,version=parts[0],parts[1]
    if len(parts) not in (5,6) or not all(re.fullmatch('[A-Za-z0-9_.+!]+',x) for x in parts):
        raise ValueError('wheel 文件名格式未知')
    with handles._handle(path,0x80,1) as hold:
        basic=handles._query(hold,0,win.BasicInfo)
        size=handles._query(hold,1,win.StandardInfo)
        if basic.attrs & handles.BAD_FILE or size.links!=1 or size.pending or size.directory or size.size<22:
            raise ValueError('wheel 属性不符合规则')
        with path.open('rb') as stream:
            stream.seek(max(0,size.size-65557))
            tail=stream.read(65557)
            index=tail.rfind(b'PK\x05\x06')
            if index<0 or len(tail)-index<22:
                raise ValueError('无法核验 wheel 索引')
            _,d1,d2,n1,n2,cdsize,offset,comment=struct.unpack_from('<4s4H2LH',tail,index)
            if d1 or d2 or n1!=n2 or n1>15000 or cdsize>4*1024*1024 or offset+cdsize>size.size or comment!=len(tail)-index-22:
                raise ValueError('wheel 索引超出可核验范围')
            with ZipFile(stream) as z:
                directory=f'{name}-{version}.dist-info/'
                headers=[]
                for entry,limit in [('METADATA',65536),('WHEEL',16384)]:
                    names=[x for x in z.infolist() if x.filename.casefold()==(directory+entry).casefold()]
                    if len(names)!=1 or names[0].file_size>limit or names[0].compress_type not in (ZIP_STORED,ZIP_DEFLATED):
                        raise ValueError('wheel 包标识或布局不受支持')
                    headers.append(BytesParser().parsebytes(z.read(names[0]),headersonly=True))
                if (package_name(headers[0].get('Name',''))!=package_name(name)
                        or headers[0].get('Version')!=version or not headers[1].get('Wheel-Version','').startswith('1.')):
                    raise ValueError('wheel 内部名称或版本不符')


def wheel_inventory(cache,selected=None):
    root=cache/'wheels'
    handles=win.WindowsHandles()
    try:
        cfg.checked_info(root)
    except FileNotFoundError:
        return {},False
    groups={}
    partial=False
    pending=[root]
    seen=0
    deadline=time.monotonic()+20
    while pending:
        current=pending.pop()
        try:
            with directory_access(current,handles),os.scandir(current) as entries:
                for entry in entries:
                    seen+=1
                    if seen>50_000 or time.monotonic()>deadline:
                        return groups,True
                    path=Path(entry.path)
                    info=entry.stat(follow_symlinks=False)
                    if not ordinary(info):
                        partial=True
                    elif stat.S_ISDIR(info.st_mode):
                        pending.append(path)
                    elif entry.name.lower().endswith('.whl'):
                        parts=entry.name[:-4].split('-')
                        try:
                            name=package_name(parts[0])
                        except ValueError:
                            partial=True
                            continue
                        if selected and name!=selected:
                            continue
                        row={'path':str(path),'bytes':info.st_size,'eligible':False}
                        groups.setdefault(name,[]).append(row)
                        try:
                            buckets=path.relative_to(root).parts[:-1]
                            if len(buckets)!=4 or any(not re.fullmatch('[0-9a-f]{'+str(n)+'}',b)
                                                      for b,n in zip(buckets,[2,2,2,50])):
                                raise ValueError('文件位于未知的 wheel 缓存布局')
                            if selected:
                                wheel_metadata(handles,path,parts)
                            row['origin']=public_origin(handles,path.parent/'origin.json',entry.name)
                            with handles.file(path) as (_,ident):
                                row.update(identity=ident,eligible=True)
                        except (OSError,ValueError,KeyError,TypeError,RuntimeError,BadZipFile):
                            row['reason']='文件、来源或缓存布局无法核验，整组保留。'
        except (OSError,ValueError):
            partial=True
    for files in groups.values():
        files.sort(key=lambda item:os.path.normcase(item['path']))
    return groups,partial
