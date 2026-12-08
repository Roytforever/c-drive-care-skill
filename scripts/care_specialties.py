"""Windows desktop product layouts and their advisory ownership evidence."""
import hashlib
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import stat
import time

from . import cache_inventory, care_rules as cr, cleanup_windows
from .care_fs import directory_access, walk


def chat_account(inv, base, family):
    if family == 'WeChat Files':
        layout, prefix = '微信 3.x / FileStorage', 'wechat-classic'
    elif family == 'xwechat_files':
        layout, prefix = '微信 4.x / xwechat_files', 'wechat4'
    else:
        layout, prefix = 'QQ 经典版 / QQ NT', 'qq'
    labels = {'cache': ('缓存', 'native'), 'attachments': ('聊天附件与媒体', 'keep'),
              'db': ('消息数据库', 'keep'), 'backup': ('聊天备份', 'keep'),
              'unknown': ('未适配的账号资料', 'keep')}
    reason = {'cache': '客户端账号内的专用缓存布局。', 'attachments': '收到的文件、图片、语音和视频可能是唯一原件。',
              'db': '消息数据库及其日志共同保存聊天记录。', 'backup': '聊天迁移或恢复使用的本地备份。',
              'unknown': '账号内其他文件的结构和版本尚未适配，保留原件。'}
    rules = []
    for kind, (label, action) in labels.items():
        for code in (('qq-classic', 'qqnt') if prefix == 'qq' else (prefix,)):
            product = {'wechat-classic':'微信 3.x', 'wechat4':'微信 4.x', 'qq-classic':'QQ 经典版', 'qqnt':'QQ NT'}[code]
            rules.append(cr.Rule(f'{code}-{kind}', product + label, action, reason[kind],
                                 cr.CHAT_STORAGE if kind == 'cache' else cr.CHAT_KEEP))

    def select(parts, _size):
        head = parts[0]
        parent = parts[1] if len(parts) > 1 else ''
        filename = parts[-1]
        code = prefix
        if prefix == 'qq':
            code = 'qqnt' if head == 'nt_qq' else 'qq-classic'
        if head in {'backup','backupfiles','backup_files','backupstorage'} or (head == 'nt_qq' and parent in {'backup','backupfiles'}):
            kind = 'backup'
        elif head in {'db_storage','msgdb'} or (code == 'wechat-classic' and head == 'msg') or (
                code == 'qqnt' and parent in {'nt_db','db','db_storage'}) or re.search(r'\.(?:db|sqlite|sqlite3)(?:-wal|-shm|-journal)?$',filename):
            kind = 'db'
        elif ((code == 'wechat-classic' and (head,parent) == ('filestorage','cache')) or
              (code == 'wechat4' and head == 'cache') or (code == 'qqnt' and parent == 'cache')):
            kind = 'cache'
        elif ((code == 'wechat-classic' and head == 'filestorage') or (code == 'wechat4' and head == 'msg') or
              (code == 'qq-classic' and head in {'filerecv','image','video','audio','record','customface','file'} ) or
              (code == 'qqnt' and len(parts) > 2 and parent == 'nt_data' and parts[2] in
               {'file','pic','video','audio','ptt','msgattach','emoji','richmedia','image'})):
            kind = 'attachments'
        else:
            kind = 'unknown'
        return f'{code}-{kind}'

    start = len(inv.rows)
    inv.scan('chat', base, rules, select,
             details={'account':base.name, 'clientLayout':layout, 'supportedVersions':[layout]})
    for row in inv.rows[start:]:
        if prefix == 'qq':
            row['clientLayout'] = 'QQ NT / nt_qq' if row['ruleId'].startswith('qqnt-') else 'QQ 经典版 / Tencent Files'
            row['supportedVersions'] = [row['clientLayout']]
        row['evidence'] += [f"账号 {base.name}，识别到 {row['clientLayout']} 目录特征。客户端当前构建版本仍需在应用中查看。"]
        if row['ruleId'].endswith('-unknown'):
            inv.warn(f'{layout} 账号含未适配布局，已单列保留。')


def residuals(inv):
    kinds = {'workspace': ('工作区', '工作区可以保存源文件、编辑器状态或尚未提交的内容。'),
             'database': ('本地数据库', '数据库及旁路日志可能含账户或工作记录。'),
             'disk': ('虚拟磁盘', '虚拟盘可能包含完整开发环境和用户文件。')}
    locations = [('roaming', name) for name in ('Obsidian','WorkBuddy','CodeBuddy CN','Code','Discord')]
    locations += [(root,name) for root in ('local','roaming') for name in ('Claude-3p','Claude')]
    for root,product in locations:
        base = inv.location(root, product)
        rules = [cr.Rule('product-residue-' + kind, product + ' ' + caption, 'keep', reason, cr.PERSONAL_KEEP)
                 for kind, (caption,reason) in kinds.items()]
        def choose(parts, _size):
            leaf = parts[-1]
            if leaf.endswith(('.vhdx','.vhd','.qcow2','.vmdk')):
                return 'product-residue-disk'
            if re.search(r'\.(?:db|sqlite|sqlite3)(?:-wal|-shm|-journal)?$',leaf):
                return 'product-residue-database'
            if any(name in {'workspaces','workspacestorage','vaults','projects','backups'} for name in parts):
                return 'product-residue-workspace'
            return None
        inv.scan('software',base,rules,choose,
                 descend=lambda p: p[0] in {'workspaces','workspacestorage','user','vaults','projects','backups','database',
                                             'databases','local storage','vm','vms','vm_bundles','data','state','storage'},
                 details={'evidence':['匹配应用资料目录、工作区结构或数据文件格式，应用卸载后其资料仍需保留。']})


def small_metadata(path, limit=256*1024):
    """Only callers' fixed metadata names; reads are pinned and bounded."""
    try:
        info = cache_inventory.checked_info(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
            return None
        if os.name == 'nt':
            h = cleanup_windows.WindowsHandles()
            with directory_access(path.parent,h):
                return h.read_private(path,limit).decode('utf-8-sig')
        return path.read_bytes().decode('utf-8-sig')
    except (OSError,ValueError,UnicodeError):
        return None


def version_key(value):
    if isinstance(value,str) and re.fullmatch(r'[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}',value):
        p = [int(n) for n in value.split('.')]
        return tuple(p + [0] * (4-len(p)))
    return None


def product_file_version(path,product):
    """Read the PE version resource through Windows, without launching the application."""
    if os.name!='nt':
        return None
    handles=cleanup_windows.WindowsHandles()
    try:
        with directory_access(path.parent,handles),handles._handle(path,0x80,1) as handle:
            std=handles._query(handle,1,cleanup_windows.StandardInfo)
            basic=handles._query(handle,0,cleanup_windows.BasicInfo)
            if std.directory or std.links!=1 or basic.attrs & handles.BAD_DIR:
                return None
            dll=ctypes.WinDLL('version')
            W=wintypes
            size_fn=cleanup_windows.api(dll,'GetFileVersionInfoSizeExW',[W.DWORD,W.LPCWSTR,ctypes.POINTER(W.DWORD)],W.DWORD)
            get=cleanup_windows.api(dll,'GetFileVersionInfoExW',[W.DWORD,W.LPCWSTR,W.DWORD,W.DWORD,ctypes.c_void_p],W.BOOL)
            query=cleanup_windows.api(dll,'VerQueryValueW',[ctypes.c_void_p,W.LPCWSTR,ctypes.POINTER(ctypes.c_void_p),ctypes.POINTER(W.UINT)],W.BOOL)
            length=size_fn(2,str(path),ctypes.byref(W.DWORD()))
            if not 0<length<=2*1024*1024:
                return None
            buffer=ctypes.create_string_buffer(length)
            if not get(2,str(path),0,length,buffer):
                return None
            def field(name):
                ptr=ctypes.c_void_p(); size=W.UINT()
                ok=query(buffer,name,ctypes.byref(ptr),ctypes.byref(size))
                return (ptr.value,size.value) if ok else (None,0)
            ptr,n=field(r'\VarFileInfo\Translation')
            if not ptr or n<4 or n>256:
                return None
            pairs=ctypes.string_at(ptr,n)
            for i in range(0,n-3,4):
                lang=int.from_bytes(pairs[i:i+2],'little'); cp=int.from_bytes(pairs[i+2:i+4],'little')
                prefix=f'\\StringFileInfo\\{lang:04x}{cp:04x}\\'
                p,k=field(prefix+'ProductName')
                if not p or k>256 or product.casefold() not in ctypes.wstring_at(p,k).casefold():
                    continue
                p,k=field(prefix+'ProductVersion')
                version=ctypes.wstring_at(p,k).rstrip('\0').strip() if p and k<=100 else ''
                if version_key(version):
                    return version
    except (OSError,ValueError):
        pass
    return None


def duplicate_download(inv,installer,product,version):
    downloads=inv.location('downloads')
    if not downloads or not version_key(version):
        return []
    try:
        info=cache_inventory.checked_info(installer)
        for candidate in (downloads/f'{product}-{version}.exe',downloads/f'{product} Setup {version}.exe'):
            if not cr.plain_marker(inv,candidate) or os.lstat(candidate).st_size!=info.st_size:
                continue
            message=f'下载目录中 {candidate.name} 的版本名和逻辑大小与安装包相符。'
            cap=768*1024*1024 if inv.deep_packages else 8*1024*1024
            if info.st_size>cap:
                return [message+'内容一致性可通过指定目录的重复检查核对。']
            deadline=time.monotonic()+min(3,inv.budget.time_left())
            signatures=[]
            handles=cleanup_windows.WindowsHandles() if os.name=='nt' else None
            from contextlib import ExitStack
            with ExitStack() as pins:
                for path in (installer,candidate):
                    pins.enter_context(directory_access(path.parent,handles))
                    if handles:
                        handle=pins.enter_context(handles._handle(path,0x80,1))
                        if handles._query(handle,0,cleanup_windows.BasicInfo).attrs & handles.BAD_DIR:
                            return [message]
                    digest=hashlib.sha256()
                    with path.open('rb') as source:
                        while chunk:=source.read(1024*1024):
                            if time.monotonic()>=deadline:
                                return [message+'内容核验达到时间上限。']
                            digest.update(chunk)
                    signatures.append(digest.digest())
            if signatures[0]==signatures[1]:
                return [message+'完整主数据流 SHA-256 相同。']
            return [message+'完整主数据流 SHA-256 不同。']
    except (OSError,ValueError):
        pass
    return []


def squirrel(inv, base, product):
    key = product.lower() + '-packages'
    def fetch_versions(child, parts):
        name = child.name
        if name.lower().startswith('app-') and version_key(name[4:]) and cr.plain_marker(inv,child / (product + '.exe')):
            versions[name[4:]] = version_key(name[4:])
    versions = {}
    discovery = walk(base,inv.drive,inv.budget,lambda *_:None,lambda _:False,fetch_versions)
    installed = max(versions,key=versions.get) if versions and not discovery.issues else None
    manifest = small_metadata(base / 'packages' / 'RELEASES') or ''
    recorded = {}
    for line in manifest.splitlines():
        match = re.fullmatch(r'[a-fA-F0-9]{40}\s+([^/\\\s]+\.nupkg)\s+([0-9]{1,16})',line.strip(),re.I)
        if match:
            recorded[match[1].casefold()] = int(match[2])
    pattern = re.compile(re.escape(product) + r'-(\d+(?:\.\d+){1,3})-(?:full|delta)\.nupkg',re.I)
    def classify(parts, size):
        if len(parts) != 1 or not parts[0].endswith('.nupkg'):
            return None
        match = pattern.fullmatch(parts[0])
        state = 'unverified'
        if installed and match and recorded.get(parts[0]) == size:
            version = match[1]
            if version == installed:
                state = 'current'
            elif version in versions:
                state = 'rollback'
            elif version_key(version) < version_key(installed):
                state = 'older'
            else:
                state = 'pending'
        return key + '-' + state
    descriptions = {'current':('当前安装版本','keep'),'rollback':('保留的回滚版本','keep'),
                    'older':('较早版本更新包','review'),'pending':('待核对的新版本更新包','keep'),
                    'unverified':('版本待核对的更新包','review')}
    rules = [cr.Rule(key+'-'+state,product+' '+label,action,
                     '按软件更新器、已展开的程序版本和 RELEASES 中的包名与文件长度分组。',
                     '在应用中确认实际运行版本和回滚需求。') for state,(label,action) in descriptions.items()]
    start = len(inv.rows)
    inv.scan('software',base/'packages',rules,classify,lambda _:False)
    for row in inv.rows[start:]:
        row.update(updateState=row['ruleId'].rsplit('-',1)[-1],installedVersion=installed,
                   supportedVersions=['Squirrel.Windows RELEASES 与 app-<版本> 安装布局'])
        if installed:
            row['evidence'].append(f'含程序文件的已展开版本中最高为 {installed}，未探测正在运行的版本。')


def gradle_runtime(inv):
    root = inv.location('home','.gradle','wrapper','dists')
    if not root or inv.budget.exhausted():
        return
    extracted = {}
    def choose(parts, size):
        if len(parts) < 3:
            return None
        match = re.fullmatch(r'gradle-([0-9]+(?:\.[0-9]+){1,3})-(bin|all)', parts[0])
        if not match:
            return None
        dist, stamp = parts[:2]
        folder = 'gradle-' + match[1]
        if len(parts) > 3 and parts[2] == folder:
            return 'gradle-runtime'
        if len(parts)==3 and parts[2]==dist+'.zip':
            token = (dist,stamp)
            if token not in extracted:
                parent = root / dist / stamp
                extracted[token] = (cr.plain_marker(inv,parent/(dist+'.zip.ok')) and
                                    cr.plain_marker(inv,parent/folder/'bin'/'gradle.bat'))
            return 'gradle-archive' if extracted[token] else 'gradle-runtime'
        return None
    inv.scan('development',root,[
        cr.Rule('gradle-runtime','Gradle 已安装运行时与未核验分发包','keep','项目可能固定引用此构建运行时。',cr.PERSONAL_KEEP),
        cr.Rule('gradle-archive','Gradle 已展开的分发包副本','review','同版本分发目录下有解压完成标记和可用的启动脚本。',
                '先确认离线重装和构建需求。')],choose)


def model_snapshots(inv,root):
    references={}
    def classify(parts,_size):
        if len(parts)<4 or not parts[0].startswith('models--') or parts[1]!='snapshots' or not re.fullmatch('[0-9a-f]{40}',parts[2]):
            return 'hf-model-data'
        repo=parts[0]
        if repo not in references and len(references)<24:
            pinned=set()
            def read_ref(path,_parts,_size):
                value=(small_metadata(path,256) or '').strip()
                if not re.fullmatch('[0-9a-f]{40}',value):
                    pinned.add(None)
                else:
                    pinned.add(value)
            coverage=walk(root/repo/'refs',inv.drive,inv.budget,read_ref)
            references[repo]=pinned if coverage.exists and not coverage.issues and None not in pinned else set()
        known=references.get(repo)
        if not known:
            return 'hf-model-data'
        return 'hf-referenced' if parts[2] in known else 'hf-historical'
    inv.scan('development',root,[
        cr.Rule('hf-model-data','Hugging Face 模型数据与未核验快照','keep',
                '数据块可能共享，私有模型、固定提交和未核验版本需要保留。',cr.PERSONAL_KEEP),
        cr.Rule('hf-referenced','Hugging Face 当前引用的模型快照','keep',
                '本地 refs 的提交值与快照目录相同。',cr.PERSONAL_KEEP),
        cr.Rule('hf-historical','Hugging Face 其他已缓存版本','review',
                '完整读取的本地 refs 未指向此快照，项目仍可能固定使用它。',
                '用 Hugging Face 缓存管理工具核对提交、仓库可访问性与本地项目配置。')],classify)
