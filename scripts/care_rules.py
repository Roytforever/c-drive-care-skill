"""Read-only Windows C: rules for application, system and personal storage."""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import math
import os
from pathlib import Path
import re
import stat
from time import monotonic

from . import browser_cache, cache_inventory, cleanup_windows
from .care_fs import Budget, SharedEntries, LimitReached, Tally, directory_access, inside, modified_at, walk, windows_folders


CATEGORY_ROOTS = {
    'browser': {'home', 'local'},
    'system': {'home', 'local', 'windows', 'programdata'},
    'software': {'home', 'local', 'roaming', 'programdata', 'downloads'},
    'development': {'home', 'local', 'roaming', 'programdata'},
    'chat': {'home', 'local', 'roaming', 'documents'},
    'personal': {'home', 'downloads', 'documents', 'desktop', 'pictures', 'videos'},
}
RULE_VERSION = '0.6.0'
VERSIONS = {
    'browser': ['Windows 稳定版 Chrome / Edge，已注册的 Chromium Simple Cache 或块缓存布局'],
    'system': ['Windows 10 / 11 标准本地目录'], 'personal': ['Windows 10 / 11 已核验的个人目录'],
    'software': ['Windows 桌面版，按已识别的安装器和正式目录布局适配'],
    'development': ['Windows 本地工具的标准缓存或仓库布局'],
    'chat': ['Windows 微信 3.x、微信 4.x、QQ 经典版和 QQ NT 的已适配布局'],
}
IMPACT = {'native':'由应用决定处理范围，相关缓存可能需要重新下载或构建。',
          'keep':'处理这些文件可能丢失用户工作、消息、模型或恢复能力。',
          'review':'移除文件可能影响离线使用、修复或恢复，需先核对其用途。',
          'preview':'网页缓存会重新下载，首次访问可能变慢。'}


@dataclass(frozen=True)
class Rule:
    key: str
    title: str
    action: str
    reason: str
    guidance: str


def row_for(category, rule, path, *, size=None, count=0, partial=False, samples=None):
    identity = f'{category}/{rule.key}/{os.path.normcase(str(path))}'
    digest = hashlib.sha256(identity.encode('utf-8', errors='surrogatepass')).hexdigest()[:16]
    return {'id': f'{rule.key}-{digest}', 'category': category, 'action': rule.action,
            'ruleId': rule.key, 'ruleVersion': RULE_VERSION, 'supportedVersions': list(VERSIONS[category]),
            'evidence': [rule.reason], 'impact': IMPACT[rule.action],
            'title': rule.title, 'path': str(path), 'logicalBytes': size, 'estimatedBytes': None,
            'count': count, 'partial': partial, 'reason': rule.reason, 'guidance': rule.guidance,
            'samples': samples or []}


class Inventory:
    def __init__(self, roots, env, budget, live, wanted=None):
        self.drive = Path(roots['drive'])
        self.env = env
        self.budget = budget
        self.live = live
        self.rows = []
        self.deep_packages = False
        self.attachments_left = 3000
        self.warnings = []
        # Compare Known Folder results to canonical rule locations before any
        # access. In particular D:, UNC, OneDrive and remapped Temp are not roots.
        self.roots = {}
        home = roots.get('home')
        if home and inside(home, self.drive) and Path(home).parent == self.drive / 'Users':
            self.roots['home'] = Path(home)
        else:
            self.warn('用户配置目录位于自定义位置或无法核验，标准用户目录规则已跳过。')
        defaults = {'windows': self.drive / 'Windows', 'programdata': self.drive / 'ProgramData'}
        if 'home' in self.roots:
            home = self.roots['home']
            defaults.update(local=home / 'AppData' / 'Local', roaming=home / 'AppData' / 'Roaming',
                            documents=home / 'Documents', downloads=home / 'Downloads',
                            desktop=home / 'Desktop', pictures=home / 'Pictures', videos=home / 'Videos')
        labels = {'local': '本地应用数据', 'roaming': '漫游应用数据', 'downloads': '下载',
                  'documents': '文档', 'desktop': '桌面', 'pictures': '图片', 'videos': '视频',
                  'windows': 'Windows 安装', 'programdata': '公共应用数据'}
        for key, expected in defaults.items():
            if wanted is not None and key not in wanted:
                continue
            actual = roots.get(key, expected)
            if actual and inside(actual, self.drive) and Path(actual) == expected:
                self.roots[key] = expected
            else:
                self.warn(f'{labels[key]}目录已重定向或无法核验，已跳过该位置。')

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def location(self, root, *parts):
        base = self.roots.get(root)
        return base.joinpath(*parts) if base else None

    def scan(self, category, path, rules, classify=None, descend=None, details=None):
        if path is None or self.budget.exhausted():
            return
        tallies = defaultdict(Tally)
        attachments = defaultdict(list)

        def visit(child, parts, size, mtime):
            key = classify(parts, size) if classify else rules[0].key
            if key is not None:
                tallies[key].add(child, size, path, mtime)
                if key.endswith('-attachments') and len(attachments[key]) < 1000 and self.attachments_left:
                    attachments[key].append({'path': child.name, 'relativePath': str(child.relative_to(path)),
                                             'bytes': size, 'modifiedAt': modified_at(mtime)})
                    self.attachments_left -= 1

        coverage = walk(path, self.drive, self.budget, visit, descend, with_mtime=True)
        if not coverage.exists:
            return
        if coverage.issues:
            self.warn(f'{rules[0].title}覆盖不完整，{coverage.describe()}。')
        for rule in rules:
            tally = tallies.get(rule.key)
            if tally or (coverage.issues and not tallies and rule is rules[0]):
                row = row_for(category, rule, path, size=tally.size if tally else None,
                              count=tally.count if tally else 0, samples=tally.samples if tally else [],
                              partial=bool(coverage.issues))
                if details:
                    row.update(details)
                if rule.key.endswith('-attachments'):
                    row['attachments'] = attachments[rule.key]
                    row['attachmentsTruncated'] = row['partial'] or row['count'] > len(row['attachments'])
                self.rows.append(row)

    def folder(self, category, path, key, title, action, reason, guidance, **filters):
        self.scan(category, path, [Rule(key, title, action, reason, guidance)], **filters)

    def preserved_redirect(self, category, key, title, raw, default):
        # A malformed setting may contain a URL/credentials, never echo it.
        path = Path(raw) if raw and cache_inventory.local_path(str(raw)) and '..' not in Path(raw).parts else default
        rule = Rule(key, title + '自定义位置', 'keep', '配置指向自定义位置，目录用途和文件归属需要核对。',
                    '请通过应用设置核实当前路径，再查看其中需要保留的内容。')
        row = row_for(category, rule, path, partial=True)
        if any(previous['id'] == row['id'] for previous in self.rows):
            return
        self.rows.append(row)
        self.warn(f'{title}使用自定义或未核验的配置，保留该位置并跳过容量统计。')


WINDOWS_STORAGE = '在 Windows 设置的“系统 → 存储 → 临时文件”中查看对应项目，按需确认。'
CHAT_STORAGE = '在聊天软件的设置中打开“存储空间”或“文件管理”，核对可处理的缓存。'
CHAT_KEEP = '如需腾出空间，先在聊天软件中备份记录并另存需要的文件。'
PERSONAL_KEEP = '先确认用途、备份和保存位置，再决定是否整理。'
TEMP_PROTECTED_EXT = {
    '.db', '.sqlite', '.sqlite3', '.sql', '.jar', '.war', '.class', '.py', '.js', '.ts', '.java',
    '.ps1', '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.md', '.csv', '.jsonl',
    '.jpg', '.jpeg', '.png', '.tiff', '.tif', '.mp4', '.mov', '.zip', '.7z', '.rar', '.bak',
}


def temp_class(parts, _size):
    filename = parts[-1]
    if (Path(filename).suffix in TEMP_PROTECTED_EXT or filename.endswith(('-wal', '-shm', '-journal'))
            or any(part.startswith(('ocr', 'jlpportable', 'codex-index-')) or part == '.git' for part in parts)):
        return 'temp-protected'
    return 'temp-review'


def system(inv):
    for path, name in [(inv.location('local', 'Temp'), '用户 Temp'), (inv.location('windows', 'Temp'), 'Windows Temp')]:
        inv.scan('system', path, [
            Rule('temp-review', name + '待核对文件', 'review', '应用和用户都能在此写入文件，文件归属需要逐项核对。',
                 '根据文件名和使用中的应用核对用途，Windows 管理的项目可到存储设置查看。'),
            Rule('temp-protected', name + '中的工作文件', 'keep', '识别到文档、OCR、程序构件、数据库或项目索引的文件特征。',
                 PERSONAL_KEEP)], temp_class)
    local_temp = inv.location('local', 'Temp')
    if local_temp:
        seen = set()
        for name in ('TEMP', 'TMP'):
            value = cache_inventory.env_value(inv.env, name)
            if value and Path(value) != local_temp and value not in seen:
                seen.add(value)
                inv.preserved_redirect('system', 'custom-temp', '用户临时目录', value, local_temp)
    specs = [
        ('windows', ('SoftwareDistribution', 'Download'), 'windows-update', 'Windows 更新下载',
         '系统更新服务管理下载和安装状态。'),
        ('local', ('D3DSCache',), 'directx-shaders', 'DirectX 着色器缓存', 'Windows 图形组件在此保存编译后的着色器。'),
        ('programdata', ('Microsoft', 'Windows', 'WER', 'ReportArchive'), 'wer-archive',
         'Windows 错误报告归档', '系统错误报告可能附有崩溃转储和诊断信息。'),
        ('programdata', ('Microsoft', 'Windows', 'WER', 'ReportQueue'), 'wer-queue',
         'Windows 待发送错误报告', '队列中可能仍有等待发送的诊断数据。'),
    ]
    for root, parts, key, title, reason in specs:
        inv.folder('system', inv.location(root, *parts), key, title, 'native', reason, WINDOWS_STORAGE)


def personal(inv, large_file_bytes):
    threshold = (f'{large_file_bytes // (1024 * 1024)} MiB' if large_file_bytes % (1024 * 1024) == 0
                 else f'{large_file_bytes} 字节')
    inv.folder('personal', inv.location('downloads'), 'large-downloads', '下载目录中的大文件', 'review',
               f'单个普通文件达到 {threshold}，可能是安装包、介质或需要保留的下载。',
               '先打开下载目录核对文件和来源，确认已有副本后再决定去留。',
               classify=lambda parts, size: 'large-downloads' if size >= large_file_bytes else None)
    chat_folders = {'wechat files', 'xwechat_files', 'tencent files'}
    for key, title in [('documents', '个人文档'), ('desktop', '桌面文件'), ('pictures', '个人图片'), ('videos', '个人视频')]:
        exclude_chat = (lambda parts: parts[0] not in chat_folders) if key == 'documents' else None
        inv.folder('personal', inv.location(key), key, title, 'keep',
                   '个人目录中的文件由用户和应用共同维护，可能是唯一副本。', PERSONAL_KEEP, descend=exclude_chat)


def plain_marker(inv, path):
    if not path or not inside(path, inv.drive) or inv.budget.exhausted():
        return False
    try:
        info = cache_inventory.checked_info(path)
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and bool(info.st_ino)
    except (OSError, ValueError):
        return False


def registered_product(subkey, product, publishers):
    """Use only specific uninstall registrations. The installation may be on another drive."""
    import winreg
    location = r'Software\Microsoft\Windows\CurrentVersion\Uninstall' + '\\' + subkey
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, location, 0, winreg.KEY_READ | view) as entry:
                    name = winreg.QueryValueEx(entry, 'DisplayName')[0]
                    publisher = winreg.QueryValueEx(entry, 'Publisher')[0]
                    try:
                        version = winreg.QueryValueEx(entry,'DisplayVersion')[0]
                    except OSError:
                        version = None
                if (isinstance(name, str) and publisher in publishers and
                        re.fullmatch(re.escape(product) + r'(?: [0-9]+(?:\.[0-9]+){1,3})?', name, re.IGNORECASE)):
                    return {'version':version if isinstance(version,str) else None}
            except OSError:
                continue
    return False


def electron_updates(inv):
    from .care_specialties import product_file_version, duplicate_download, version_key
    items = [
        ('Obsidian', 'obsidian-updater', 'bd400747-f0c1-5638-a859-982036102edf', ('Obsidian', 'Dynalist Inc.')),
        ('WorkBuddy', '@genieworkbuddy-desktop-updater', 'BFD312E9-1019-4F57-9F44-F86246833B50',
         ('Tencent Technology (Shenzhen) Company Limited',)),
    ]
    for product, directory, registration, publishers in items:
        cache = inv.location('local', directory)
        if not cache or inv.budget.exhausted():
            continue
        try:
            if not stat.S_ISDIR(cache_inventory.checked_info(cache).st_mode):
                continue
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            inv.warn(f'{product} 更新目录无法安全核验，已跳过。')
            continue
        owned = inv.live and registered_product(registration, product, publishers)
        installed = owned.get('version') if owned else None
        if not owned:
            places = [inv.location('local', 'Programs', product), inv.location('local', product),
                      inv.drive / 'Program Files' / product, inv.drive / 'Program Files (x86)' / product]
            for base in places:
                if base and plain_marker(inv, base / (product + '.exe')):
                    name, uncertain = read_config(inv, base / 'resources' / 'app-update.yml',
                                                  'updaterCacheDirName', syntax='yaml')
                    if not uncertain and name == directory:
                        owned = True
                        installed = product_file_version(base / (product+'.exe'),product)
                        break
        if not owned:
            continue
        current = product.casefold() + '-installer'
        pending = product.casefold() + '-pending'
        package = product_file_version(cache/'installer.exe',product)
        original, installed_key = version_key(package),version_key(installed)
        state='unverified'
        if original and installed_key:
            state='older' if original<installed_key else 'pending' if original>installed_key else 'current'
        evidence=['匹配应用安装标记及专用 updater 目录中的 installer.exe。']
        if installed:
            evidence.append('已安装产品版本为 '+installed+'。')
        if package:
            evidence.append('安装包的 PE 产品标识和版本资源为 '+product+' '+package+'。')
            evidence.extend(duplicate_download(inv,cache/'installer.exe',product,package))
        info={'installedVersion':installed,'packageVersion':package,'updateState':state,'evidence':evidence,
              'supportedVersions':['Electron NSIS updater 的 installer.exe / pending 布局']}
        inv.folder('software', cache, current, product + ' 更新器安装包', 'keep' if state in {'current','pending'} else 'review',
                   '应用安装标记对应此更新器，根目录的 installer.exe 可供增量更新复用。',
                   '先在应用内检查当前版本及更新状态，再核对保留安装包的需要。',
                   classify=lambda parts, size: current if parts == ('installer.exe',) else None,
                   descend=lambda _: False, details=info)
        def pending_entry(parts, _size):
            if len(parts) != 1:
                return None
            name = parts[0]
            if (name in {'update-info.json', 'installer.exe', 'package.7z'}
                    or (name.startswith(product.casefold()) and name.endswith('.exe'))):
                return pending
            return None
        inv.folder('software', cache / 'pending', pending, product + ' 待安装更新', 'keep',
                   '更新器的 pending 目录含暂存的更新文件，应用可能在重启时安装。',
                   '通过应用完成更新后再检查这个位置。', classify=pending_entry, descend=lambda _: False,
                   details={'installedVersion':installed,'updateState':'pending',
                            'supportedVersions':['Electron updater pending 更新暂存布局']})


def software(inv):
    from .care_specialties import residuals, squirrel
    electron_updates(inv)
    # A Squirrel install owns its packages only when the sibling Update.exe is present.
    for name in ('Discord', 'slack', 'Postman', 'GitHubDesktop', 'Microsoft/Teams'):
        base = inv.location('local', *name.split('/'))
        if not base or not plain_marker(inv, base / 'Update.exe'):
            continue
        product = name.split('/')[-1]
        squirrel(inv,base,product)
    residuals(inv)
    for root, parts, key, title, action, reason, guidance in [
        ('programdata', ('NVIDIA Corporation', 'Downloader'), 'nvidia-downloads', 'NVIDIA 驱动下载', 'review',
         '驱动下载器的本机目录可能含离线安装包和下载元数据。', '在 NVIDIA 应用中确认当前驱动、安装状态及离线安装包用途。'),
        ('programdata', ('Package Cache',), 'installer-repair', '安装程序修复与回滚包', 'keep',
         '安装器可能依靠此位置修复、升级或卸载已安装软件。', '通过 Windows“已安装的应用”维护对应软件。'),
        ('local', ('Microsoft', 'Office', '16.0', 'OfficeFileCache'), 'office-doc-cache', 'Office 文档缓存', 'keep',
         'Office 在此保存与文档同步有关的本地数据，可能有尚未上传的修改。', '在 Office 中检查正在同步的文件并保存本地副本。'),
        ('roaming', ('Code', 'CachedExtensionVSIXs'), 'vscode-vsix', 'Visual Studio Code 扩展安装包', 'review',
         '此目录保存扩展包，可能用于离线安装或版本回退。', '通过扩展面板核对已安装版本和离线安装需求。'),
    ]:
        inv.folder('software', inv.location(root, *parts), key, title, action, reason, guidance)


def chat(inv):
    from .care_specialties import chat_account
    if inv.live:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Tencent\WeChat') as key:
                configured=winreg.QueryValueEx(key,'FileSavePath')[0]
            if (isinstance(configured,str) and configured.casefold() not in {'mydocument:','', 'my documents'} and
                    Path(configured) not in {inv.location('documents'),inv.location('documents','WeChat Files')}):
                inv.warn('微信客户端设置了自定义文件位置，本次仅覆盖标准目录中实际识别的账号。')
        except OSError:
            pass
    # Account directories are discovered only one level below the known product folder.
    products = [('WeChat Files', '微信', re.compile(r'[a-z0-9][a-z0-9_-]{2,90}', re.ASCII)),
                ('xwechat_files', '微信 4', re.compile(r'wxid_[a-z0-9_-]{2,90}', re.ASCII)),
                ('Tencent Files', 'QQ', re.compile(r'[1-9][0-9]{3,15}', re.ASCII))]
    for folder, name, pattern in products:
        root = inv.location('documents', folder)
        if not root or inv.budget.exhausted():
            continue
        accounts = []
        unrecognized = []

        def account(child, parts):
            if pattern.fullmatch(parts[0]) and parts[0] not in {'applet', 'all_users', 'backupfiles'}:
                accounts.append(child)
            elif parts[0] not in {'applet','all_users','all users','backupfiles','wmpf', 'plugins'}:
                unrecognized.append(1)

        found = walk(root, inv.drive, inv.budget, lambda *_: None, lambda _: False, account)
        if found.issues:
            inv.warn(f'{name}账号目录覆盖不完整，{found.describe()}。')
        if unrecognized:
            inv.warn(f'{name}标准位置中还有 {len(unrecognized)} 个未适配账号或布局目录，未计入容量。')
        if len(accounts) > 16:
            inv.warn(f'{name}账号数量超过 16 个，本次仅核对前 16 个目录。')
        for base in sorted(accounts, key=lambda path: path.name.casefold())[:16]:
            if inv.budget.exhausted():
                break
            chat_account(inv,base,folder)
    for base, parts in [('roaming', ('Tencent', 'QQ', 'Cache')), ('local', ('Tencent', 'QQ', 'Cache')),
                        ('roaming', ('QQ', 'Cache'))]:
        inv.folder('chat', inv.location(base, *parts), 'qq-cache', 'QQ 客户端缓存', 'native',
                   'QQ 客户端的标准缓存子目录与账号的接收文件目录分开存放。', CHAT_STORAGE)


def read_config(inv, path, wanted, section=None, syntax='ini'):
    if path is None or not inside(path, inv.drive) or inv.budget.exhausted():
        return None, True
    try:
        info = cache_inventory.checked_info(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None, True
        # Recheck on opening. Only the requested path setting is returned.
        handles = cleanup_windows.WindowsHandles() if os.name == 'nt' else None
        with directory_access(path.parent, handles):
            if handles is None:
                result = cache_inventory.read_setting(path, wanted, section, syntax)
            else:
                # Hold the path without delete/write sharing while the existing
                # bounded parser opens it. OPEN_REPARSE_POINT guards the final component.
                with handles._handle(path, 0x80, 1) as handle:
                    basic = handles._query(handle, 0, cleanup_windows.BasicInfo)
                    std = handles._query(handle, 1, cleanup_windows.StandardInfo)
                    if basic.attrs & cache_inventory.SPECIAL or std.directory or std.pending or std.links != 1:
                        return None, True
                    result = cache_inventory.read_setting(path, wanted, section, syntax)
        return result['value'], result['uncertain']
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError):
        return None, True


def cache_setting(inv, key):
    """Return a literal location and any uncertainty. External config files are never opened."""
    env = lambda name: cache_inventory.env_value(inv.env, name)
    direct = {'npm': 'NPM_CONFIG_CACHE', 'pip': 'PIP_CACHE_DIR', 'pnpm': 'PNPM_CONFIG_STORE_DIR',
              'uv': 'UV_CACHE_DIR', 'gradle': 'GRADLE_USER_HOME', 'playwright': 'PLAYWRIGHT_BROWSERS_PATH',
              'ollama': 'OLLAMA_MODELS', 'huggingface': 'HF_HUB_CACHE', 'codex': 'CODEX_HOME'}
    raw = env(direct[key]) if key in direct else None
    if raw is not None:
        if key == 'gradle':
            raw = os.path.join(raw, 'caches')
        return raw, False
    if key == 'huggingface':
        legacy = env('HUGGINGFACE_HUB_CACHE')
        base = env('HF_HOME')
        xdg = env('XDG_CACHE_HOME')
        return legacy or (os.path.join(base, 'hub') if base else
                          os.path.join(xdg, 'huggingface', 'hub') if xdg else None), False
    if key not in {'npm', 'pip', 'pnpm', 'uv'}:
        return None, False
    npm_file = inv.location('home', '.npmrc')
    global_npm = inv.location('roaming', 'npm', 'etc', 'npmrc')
    if key in {'npm', 'pnpm'}:
        # A custom config file may override the cache. Its contents are private.
        for name, allowed in [('NPM_CONFIG_USERCONFIG', npm_file), ('NPM_CONFIG_GLOBALCONFIG', global_npm)]:
            if env(name) and Path(env(name)) != allowed:
                return None, True
        npm_key = 'cache' if key == 'npm' else 'store-dir'
        settings = [(p, npm_key, None, 'ini') for p in (global_npm, npm_file)]
        if key == 'pnpm':
            if env('XDG_CONFIG_HOME'):
                return None, True
            settings.append((inv.location('local', 'pnpm', 'config', 'config.yaml'), 'storeDir', None, 'yaml'))
    elif key == 'pip':
        override = env('PIP_CONFIG_FILE')
        if override and os.path.normcase(override) == os.path.normcase(os.devnull):
            return None, False
        paths = [inv.location('programdata', 'pip', 'pip.ini'), inv.location('home', 'pip', 'pip.ini'),
                 inv.location('roaming', 'pip', 'pip.ini')]
        if (override and Path(override) not in paths) or env('VIRTUAL_ENV'):
            return None, True
        if override:
            paths.append(Path(override))
        settings = [(p, 'cache-dir', 'global', 'ini') for p in paths]
    else:
        if env('UV_CONFIG_FILE'):
            return None, True
        settings = [(inv.location(root, 'uv', 'uv.toml'), 'cache-dir', None, 'toml')
                    for root in ('programdata', 'roaming')]
    value, uncertain = None, False
    for args in settings:
        found, unsupported = read_config(inv, *args)
        if found is not None:
            value = found
        uncertain |= unsupported
    return value, uncertain


def development(inv):
    from .care_specialties import gradle_runtime, model_snapshots
    packages = '先用包管理器核对当前缓存位置和占用，再检查离线构建和项目依赖。'
    items = [
        ('npm', 'local', ('npm-cache',), 'npm 内容缓存', 'native', 'npm 的 _cacache 保存下载的包和内容索引。', packages),
        ('pip', 'local', ('pip', 'Cache'), 'pip 包缓存', 'native', 'pip 的标准缓存保存下载响应和构建得到的 wheel。', packages),
        ('pnpm', 'local', ('pnpm', 'store'), 'pnpm 包存储', 'native', '多个项目可以共享同一份构件，链接项需要由 pnpm 管理。', packages),
        ('uv', 'local', ('uv', 'cache'), 'uv 包缓存', 'native', 'uv 的标准缓存用于下载安装包和复用构建结果。', packages),
        ('maven', 'home', ('.m2', 'repository'), 'Maven 本地仓库', 'keep', '本地仓库可能保存尚未发布的私有构件。', PERSONAL_KEEP),
        ('gradle', 'home', ('.gradle', 'caches'), 'Gradle 构建缓存', 'review', '依赖和构建产物可能用于离线构建。', packages),
        ('playwright', 'local', ('ms-playwright',), 'Playwright 浏览器运行时', 'keep', '测试项目可固定使用已安装版本，活跃引用尚未排除。', packages),
        ('ollama', 'home', ('.ollama', 'models'), 'Ollama 本地与私有模型', 'keep', '模型、私有导入数据和清单可能是唯一副本或被本地应用共享。',
         '可用 ollama list 核对模型，保留仍在使用和难以重新取得的版本。'),
        ('huggingface', 'home', ('.cache', 'huggingface', 'hub'), 'Hugging Face 模型缓存', 'review',
         '版本快照与数据块有关联，模型可能需要权限才能重新取得。', '通过 Hugging Face 的缓存管理工具核对仓库和版本。'),
        ('codex', 'home', ('.codex',), 'Codex 会话与本地状态', 'keep',
         '会话、配置、数据库和相关日志可能记录正在进行的工作。', '通过 Codex 查看会话并先备份需要保留的历史。'),
    ]
    for key, root, parts, title, action, reason, guidance in items:
        default = inv.location(root, *parts)
        if not default or inv.budget.exhausted():
            continue
        raw, uncertain = cache_setting(inv, key)
        location = cache_inventory.expand(str(raw), inv.env, inv.roots['home']) if raw is not None else None
        if uncertain or (location is not None and Path(location) != default):
            inv.preserved_redirect('development', key, title, location, default)
            continue
        filters = {}
        if key == 'npm':
            default = default / '_cacache'
        elif key == 'huggingface':
            model_snapshots(inv,default)
            continue
        elif key == 'pip':
            for directory in ('http','http-v2'):
                inv.folder('development',default/directory,'pip-http','pip HTTP 下载缓存','keep',
                           'HTTP 响应存储与 wheel 构建缓存分别维护。','保留响应缓存，按包名预览仅核对 wheels 子目录。')
            inv.folder('development',default/'wheels','pip-wheel-package','pip 本地构建 wheel','native',
                       '专用 wheels 目录可能由多个 Python 环境共享。',
                       '在 pip 专清中选择实际虚拟环境，按精确包名核对所有 wheel 版本。')
            continue
        elif key == 'codex':
            history_dirs = {'sessions', 'archived_sessions', 'memories', 'shell_snapshots', 'log'}
            history_files = {'config.toml', 'auth.json', 'history.jsonl', 'session_index.jsonl'}
            def codex_file(parts, _size):
                if parts[0] in history_dirs or (len(parts) == 1 and
                        (parts[0] in history_files or re.fullmatch(r'[a-z_0-9-]+\.sqlite(?:-wal|-shm|-journal)?', parts[0]))):
                    return 'codex'
                return None
            filters = {'classify': codex_file, 'descend': lambda parts: parts[0] in history_dirs}
        inv.folder('development', default, key, title, action, reason, guidance, **filters)
    if not cache_inventory.env_value(inv.env,'GRADLE_USER_HOME'):
        gradle_runtime(inv)


def browser_allocation(handles, path, record):
    """Check identity and allocation on the same Win32 handle as the confirmation workflow."""
    if handles is None:  # Portable fixture runs only. A live report is restricted to Windows.
        info = os.lstat(path)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                (info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns) !=
                (record['inode'], record['device'], record['bytes'], record['mtimeNs'])):
            raise ValueError
        return info.st_blocks * 512 if hasattr(info, 'st_blocks') else None
    with handles.file(path) as (handle, identity):
        file_id = int.from_bytes(bytes.fromhex(identity['id']), 'little')
        # GetFileInformationByHandleEx reports modification time in 100 ns since 1601.
        mtime_ns = (identity['modified'] - 116444736000000000) * 100
        if ((file_id, int(identity['volume']), identity['bytes'], mtime_ns) !=
                (record['inode'], record['device'], record['bytes'], record['mtimeNs'])):
            raise ValueError
        if identity['attributes'] & (0x200 | 0x800):
            return None  # Sparse or compressed allocation needs a different measure.
        allocated = handles._query(handle, 1, cleanup_windows.StandardInfo).allocated
        return allocated if allocated >= 0 else None


def verified_browser_files(inv, root, files, available):
    tally = Tally()
    total_allocated = 0
    unknown_allocation = False
    skipped = False
    scope = inv.budget.scope()
    seen = set()
    handles = cleanup_windows.WindowsHandles() if os.name == 'nt' else None
    try:
        with directory_access(root, handles):
            for record in files:
                scope.take()
                if tally.count >= available:
                    skipped = True
                    break
                name = record['name']
                if (not browser_cache.safe_cached_filename(name) or name in seen
                        or root / name != Path(record['path'])):
                    skipped = True
                    continue
                seen.add(name)
                try:
                    allocated = browser_allocation(handles, root / name, record)
                except (OSError, ValueError):
                    skipped = True
                    continue
                tally.add(root / name, record['bytes'], modified=record['mtimeNs']/1_000_000_000)
                if allocated is None:
                    unknown_allocation = True
                else:
                    total_allocated += allocated
    except (OSError, ValueError, LimitReached):
        skipped = True
    estimate = None if unknown_allocation or skipped or not tally.count else total_allocated
    return tally, estimate, skipped


def browsers(inv, inventory, live):
    local = inv.roots.get('local')
    if not local:
        return
    if inventory is None:
        if not live:
            return
        try:
            if not stat.S_ISDIR(cache_inventory.checked_info(local).st_mode):
                raise ValueError
        except (OSError, ValueError):
            inv.warn('浏览器本地应用目录无法核验，网页缓存规则已跳过。')
            return
        entries = min(browser_cache.MAX_ENTRIES, max(1, inv.budget.remaining // 3))
        seconds = min(browser_cache.MAX_SECONDS, inv.budget.time_left() / 3)
        if seconds <= 0 or inv.budget.exhausted():
            return
        # Reserve a slice up front; legacy inventory aggregates omit attempted
        # entries when a directory changes in the middle of enumeration.
        entries = inv.budget.claim(entries)
        if not entries:
            inv.warn('浏览器专项达到分类预算，可单独复查。')
            return
        inventory = browser_cache.discover_browser_cache(max_entries=entries, max_seconds=seconds)
        visited = inventory.get('limits', {}).get('visitedEntries')
        if type(visited) is int and 0 <= visited <= entries:
            inv.budget.release(entries - visited)
    for warning in inventory.get('warnings', []):
        inv.warn(warning)
    seen = set()
    # Each fresh browser plan caps accepted files at 5,000 across its profiles.
    from .cleanup_executor import MAX_FILES
    remaining = dict.fromkeys(browser_cache.BROWSERS, MAX_FILES)
    for group in inventory['rules']:
        browser, profile, status = group['browser'], group['profile'], group['status']
        if status == 'missing' or browser not in browser_cache.BROWSERS:
            continue
        product = 'Microsoft Edge' if browser == 'edge' else 'Google Chrome'
        if not profile or not browser_cache.PROFILE.fullmatch(profile) or not group['root']:
            inv.warn(f'{product} 的配置目录无法核验，网页缓存大小未知。')
            continue
        vendor, name, _ = browser_cache.BROWSERS[browser]
        root = local / vendor / name / 'User Data' / profile / 'Cache' / 'Cache_Data'
        if root != Path(group['root']) or root in seen:
            continue
        seen.add(root)
        count = group['knownFileCount']
        size = group['knownBytes']
        if status == 'ready' and not count:
            continue
        action = 'native'
        reason = group['message']
        guidance = browser_cache.OFFICIAL
        samples = []
        estimate = None
        partial = status in ('unknown', 'partial') or bool(group['skipReasons'].get('unsafe-or-unreadable'))
        if not count and (status in ('unsupported', 'unknown', 'partial') or group['skipped']):
            partial = True
            size = None
        if status == 'ready':
            verified, estimate, skipped = verified_browser_files(inv, root, group['files'], remaining[browser])
            remaining[browser] -= verified.count
            partial |= skipped
            if verified.count and (not live or browser_cache.browser_running(browser) is False):
                action = 'preview'
                samples = verified.samples
                reason = f'已核验 {verified.count} 个 Chromium 独立缓存条目，可重新生成逐文件确认预览。'
                guidance = '保持浏览器完全退出，生成新的文件清单后核对路径和大小。'
            else:
                partial = True
                estimate = None
                reason = '目前无法核验可进入预览的独立文件或浏览器退出状态。'
        if partial:
            inv.warn(f'{product} {profile} 网页缓存覆盖不完整，部分条目或进程状态需要重新核验。')
        rule = Rule('web-cache-' + browser, product + ' 网页缓存 · ' + profile, action, reason, guidance)
        row = row_for('browser', rule, root, size=size, count=count, partial=partial, samples=samples)
        row.update(browser=browser, profile=profile, estimatedBytes=estimate)
        inv.rows.append(row)


def readable_size(size):
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if size < 1024 or unit == 'TiB':
            return f'{size:g} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024


def progress_message(title, rows):
    if not rows:
        return f'已检查{title}，本次没有记录到匹配项目。'
    measured = [row for row in rows if row['logicalBytes'] is not None]
    ranked = sorted(measured, key=lambda row: row['logicalBytes'], reverse=True)
    examples = '、'.join(f"{row['title']} {readable_size(row['logicalBytes'])}" for row in ranked[:2])
    message = f'已检查{title}，发现 {len(rows)} 项'
    if measured:
        count = sum(row['count'] for row in measured)
        size = sum(row['logicalBytes'] for row in measured)
        message += f'，已识别 {count} 个文件，共 {readable_size(size)}。{examples}'
    return message + '。'


def daily_findings(progress, options):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    categories = ('development', 'browser', 'system', 'software', 'personal', 'chat')
    labels = {'browser': '浏览器网页缓存', 'system': 'Windows 和临时文件', 'software': '常用软件更新与安装文件',
              'development': '开发工具和 AI 存储', 'chat': '微信和 QQ 存储', 'personal': '个人文件与大文件下载'}
    shared = SharedEntries(options['max_entries'], categories)
    deadline = monotonic() + options['max_seconds']

    def scan(category):
        try:
            seconds = deadline - monotonic()
            if seconds <= 0:
                return {'findings': [], 'warnings': [labels[category] + '达到整体时间上限，需单独复查。']}
            limits = {**options, 'max_seconds': seconds}
            return collect_findings(category=category, _daily_budget=shared, **limits)
        finally:
            shared.finish(category)

    by_category = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {pool.submit(scan, key): key for key in categories}
        for job in as_completed(jobs):
            key = jobs[job]
            item = by_category[key] = job.result()
            if progress:
                progress(progress_message(labels[key], item['findings']))
    result = {'findings': [], 'warnings': [], 'coverageByCategory': {}}
    for key in ('browser', 'system', 'software', 'chat', 'personal', 'development'):
        part = by_category[key]
        result['findings'].extend(part['findings'])
        result['warnings'].extend(w for w in part['warnings'] if w not in result['warnings'])
        missing = {'elapsedMs': 0, 'findings': 0, 'warnings': len(part['warnings']), 'partialFindings': 0,
                   'budgetWarnings': sum('时间上限' in w for w in part['warnings']), 'unmeasured': True}
        result['coverageByCategory'][key] = part.get('coverageByCategory', {}).get(key, missing)
    return result


def collect_findings(on_progress=None, *, category=None, roots=None, env=None, browser_inventory=None,
                     max_entries=100_000, max_seconds=36, scope_entries=8_000, scope_seconds=1.6,
                     large_file_bytes=100 * 1024 * 1024, _daily_budget=None):
    """Survey standard C: locations. Injected roots/inventory isolate filesystem tests.

    File counts and logicalBytes cover only ordinary single-link files seen.
    An incomplete scope with zero verified files has null size. Only an
    eligible browser preview can carry a separately measured allocated-space estimate.
    """
    if category is not None and (not isinstance(category, str) or category not in CATEGORY_ROOTS):
        raise ValueError('未知的体检分类')
    wanted = CATEGORY_ROOTS.get(category)
    for limit in (max_entries, scope_entries, large_file_bytes):
        if type(limit) is not int or limit < 1:
            raise ValueError('条目数和大文件门槛必须是正整数')
    for limit in (max_seconds, scope_seconds):
        if type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0:
            raise ValueError('扫描时间必须是有限正数')
    budget = Budget(max_entries, max_seconds, scope_entries, scope_seconds)
    live = roots is None
    if live and os.name != 'nt':
        return {'findings': [], 'warnings': ['本次体检需要 Windows 本地 C 盘的标准目录。']}
    if live and category is None and browser_inventory is None:
        return daily_findings(on_progress, dict(max_entries=max_entries,max_seconds=max_seconds,scope_entries=scope_entries,
                              scope_seconds=scope_seconds,large_file_bytes=large_file_bytes,env=env))
    roots = windows_folders(wanted) if live else roots
    if not cache_inventory.local_path(str(roots['drive'])) or '..' in Path(roots['drive']).parts:
        raise ValueError('体检范围必须是本地绝对路径')
    if live and cleanup_windows.WindowsHandles().drive_type(str(roots['drive'])) != 3:
        return {'findings': [], 'warnings': ['C 盘不是可核验的本地固定磁盘。']}
    inv = Inventory(roots, os.environ if env is None and live else (env or {}), budget, live, wanted)
    inv.deep_packages = category == 'software' and _daily_budget is None
    stages = [
        ('browser', '浏览器网页缓存', lambda: browsers(inv, browser_inventory, live)),
        ('system', 'Windows 和临时文件', lambda: system(inv)),
        ('software', '常用软件更新与安装文件', lambda: software(inv)),
        ('chat', '微信和 QQ 存储', lambda: chat(inv)),
        ('personal', '个人文件与大文件下载', lambda: personal(inv, large_file_bytes)),
        ('development', '开发工具和 AI 存储', lambda: development(inv)),
    ]
    stages = [stage for stage in stages if category is None or stage[0] == category]
    coverage = {}
    for index, (key, title, scan) in enumerate(stages):
        if budget.exhausted():
            inv.warn('达到整体时间或条目上限，剩余目录未完成核对。')
            break
        # Reserve half a fair share for each later category. Unused capacity
        # returns immediately, and a Temp tree cannot consume the entire scan.
        later = len(stages) - index - 1
        entries = max(1, budget.remaining - later * (max_entries // (len(stages) * 2)))
        seconds = max(0, budget.time_left() - later * max_seconds / (len(stages) * 2))
        stage_budget = Budget(entries, seconds, scope_entries, scope_seconds, _daily_budget, key)
        inv.budget = stage_budget
        start = len(inv.rows)
        warning_start = len(inv.warnings)
        stage_start = monotonic()
        try:
            scan()
        except (OSError, ValueError):
            inv.warn(f'{title}的本地元数据暂时无法读取，已保留其他已识别项目。')
        budget.remaining -= entries - stage_budget.remaining
        if later and stage_budget.exhausted():
            inv.warn(f'{title}达到分类预算，可单独运行此分类继续核对。')
        warnings = inv.warnings[warning_start:]
        coverage[key] = {'elapsedMs': round((monotonic() - stage_start) * 1000),
                         'findings': len(inv.rows) - start, 'warnings': len(warnings),
                         'partialFindings': sum(row['partial'] for row in inv.rows[start:]),
                         'budgetWarnings': sum('预算' in w or '扫描上限' in w for w in warnings)}
        if on_progress:
            on_progress(progress_message(title, inv.rows[start:]))
    if budget.exhausted():
        inv.warn('达到整体时间或条目上限，剩余目录未完成核对。')
    return {'findings': inv.rows, 'warnings': inv.warnings, 'coverageByCategory': coverage}
