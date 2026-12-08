"""Exact, single-use pip wheel package plans for a selected, installed Windows venv."""
import argparse
from contextlib import ExitStack
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import sys
import time

from . import care_state, cleanup_windows as win, pip_env
from .care_fs import Budget, directory_access, ordinary, walk
from .cleanup_executor import encode, write_new
from .care_rules import RULE_VERSION


RULE_ID='pip-wheel-package'
IMPACT='该包所有已列出的本地构建 wheel 会被删除。共享缓存的其他环境可能需要重新下载或构建该包。'
MAX_FILES=200
TTL=15*60


def store():
    return win.local_app_data()/'CDriveCareSkill'/'PipPlans'


def list_packages(python):
    env,cache=pip_env.environment(python)
    groups,partial=pip_env.wheel_inventory(cache)
    prefs=care_state.read_state()['ignored']
    packages=[]
    for name,files in sorted(groups.items()):
        eligible=not partial and len(files)<=MAX_FILES and all(
            f['eligible'] and not care_state.is_ignored(RULE_ID,f['path'],prefs) for f in files)
        packages.append({'name':name,'count':len(files),'logicalBytes':sum(f['bytes'] for f in files),
                         'canPreview':eligible})
    http=[]
    budget=Budget(8000,1,4000,0.5)
    for dirname in ('http','http-v2'):
        path=cache/dirname
        item={'path':str(path),'count':0,'logicalBytes':0,'partial':False,'action':'keep'}
        def count_response(_path,_parts,size):
            item['count']+=1
            item['logicalBytes']+=size
        coverage=walk(path,Path(cache.anchor),budget,count_response)
        if coverage.exists:
            item['partial']=bool(coverage.issues)
            if item['partial'] and not item['count']:
                item['logicalBytes']=None
            http.append(item)
    return {'status':'listed','python':env['python'],'pipVersion':env['pipVersion'],'cache':str(cache),
            'ruleId':RULE_ID,'ruleVersion':RULE_VERSION,'packages':packages,'partial':partial,
            'httpCaches':[str(cache/'http'),str(cache/'http-v2')],'http':http}


def public_plan(plan):
    return {'ruleId':RULE_ID,'ruleVersion':RULE_VERSION,'planId':plan['id'],'python':plan['environment']['python'],
            'pipVersion':plan['environment']['pipVersion'],'cache':plan['environment']['cache'],
            'package':plan['package'],'impact':IMPACT,'count':len(plan['files']),
            'files':[{'path':f['path'],'bytes':f['bytes']} for f in plan['files']],
            'logicalBytes':sum(f['bytes'] for f in plan['files']),'expiresAtUnix':plan['expires']}


def preview(python,package):
    name=pip_env.package_name(package)
    env,cache=pip_env.environment(python)
    groups,partial=pip_env.wheel_inventory(cache,name)
    files=groups.get(name,[])
    prefs=care_state.read_state()['ignored']
    if (partial or not files or len(files)>MAX_FILES or
            any(not f['eligible'] or care_state.is_ignored(RULE_ID,f['path'],prefs) for f in files)):
        return {'status':'nothing-to-confirm','ruleId':RULE_ID,'ruleVersion':RULE_VERSION,'package':name,
                'partial':partial,'count':len(files),'files':[
                    {'path':f['path'],'bytes':f['bytes'],'reason':f.get('reason')} for f in files],
                'reason':'整组没有完整通过环境、公开来源、文件身份、数量及忽略规则核验。'}
    now=int(time.time())
    plan={'id':secrets.token_hex(16),'created':now,'expires':now+TTL,'package':name,'environment':env,
          'files':files,'ruleId':RULE_ID,'ruleVersion':RULE_VERSION}
    handles=win.WindowsHandles()
    parent=store()
    with handles.directory(parent,create_below=parent.parents[1]):
        directory=parent/plan['id']
        win.create_private_directory(directory)
        with handles.directory(directory):
            write_new(directory/'review.json',encode(public_plan(plan)))
            write_new(directory/'plan.sealed',win.crypt(encode(plan),True))
    return dict(public_plan(plan),status='awaiting-user',review=str(directory/'review.json'))


def terminal_confirm(plan,review):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError('执行需要用户在本机交互终端确认')
    print(f"环境 {plan['environment']['python']}\n包 {plan['package']}，共 {len(plan['files'])} 个 wheel。")
    for file in plan['files']:
        print(f"  {file['path']}  ({file['bytes']} B)")
    print(IMPACT+'\n'+str(review))
    phrase='WHEEL '+hashlib.sha256(encode(plan)).hexdigest()[:8]
    return input(f'核对后手动输入 {phrase}，其他输入取消。\n> ')==phrase


def fresh(plan,key):
    if (plan['id']!=key or plan['ruleId']!=RULE_ID or plan['ruleVersion']!=RULE_VERSION or
            not plan['created']<=int(time.time())<plan['expires']<=plan['created']+TTL or
            not 0<len(plan['files'])<=MAX_FILES):
        raise ValueError('规则或计划已更新或过期，请重新预览')


def group_names(root, name, handles):
    """Final name-set check while all original target files are exclusively pinned."""
    pending=[root]
    found=set()
    visited=0
    deadline=time.monotonic()+20
    while pending:
        directory=pending.pop()
        with directory_access(directory,handles),os.scandir(directory) as entries:
            for entry in entries:
                visited+=1
                if visited>50_000 or time.monotonic()>=deadline:
                    raise ValueError('无法完成最后一次包名集合核验')
                if not ordinary(entry.stat(follow_symlinks=False)):
                    raise ValueError('wheel 缓存出现链接或云占位')
                path=Path(entry.path)
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                elif entry.name.lower().endswith('.whl') and pip_env.package_name(entry.name.split('-',1)[0])==name:
                    found.add(path)
    return found


def apply_plan(plan,handles,prefs,rows,journal):
    selected=plan['files']
    if any(care_state.is_ignored(RULE_ID,f['path'],prefs) for f in selected):
        raise ValueError('规则或组选中文件已被忽略，整组保留。')
    env,cache=pip_env.environment(plan['environment']['python'])
    if encode(env)!=encode(plan['environment']):
        raise ValueError('Python 环境、pip 版本或缓存配置已变化，需重新预览。')
    groups,partial=pip_env.wheel_inventory(cache,plan['package'])
    if partial or encode(groups.get(plan['package'],[]))!=encode(selected):
        raise ValueError('匹配文件、身份或来源证据已变化，需重新预览。')
    targets={Path(f['path']) for f in selected}
    with ExitStack() as pins:
        for directory in sorted({p.parent for p in targets}):
            pins.enter_context(directory_access(directory,handles))
        origins={}
        for file in selected:
            origin=Path(file['path']).parent/'origin.json'
            if origin not in origins:
                pins.enter_context(handles._handle(origin,0x80,1))
                origins[origin]=pip_env.public_origin(handles,origin,Path(file['path']).name)
            if origins[origin]!=file['origin']:
                raise ValueError('确认期间 wheel 来源已发生变化，整组保留。')
        pinned=[]
        for file in selected:
            path=Path(file['path'])
            handle,observed=pins.enter_context(handles.file(path,allow_delete=True))
            if observed!=file['identity']:
                raise ValueError('确认期间文件身份发生变化，整组保留。')
            pinned.append((file,handle))
        if group_names(cache/'wheels',plan['package'],handles)!=targets:
            raise ValueError('最后核对时出现新增或移出的 wheel，整组保留。')
        if encode(pip_env.environment(plan['environment']['python'])[0])!=encode(plan['environment']):
            raise ValueError('最后核对时环境配置已改变，整组保留。')
        fresh(plan,plan['id'])
        for file,handle in pinned:
            def append(status):
                journal.write(json.dumps({'path':file['path'],'status':status},ensure_ascii=False)+'\n')
                journal.flush()
                os.fsync(journal.fileno())
            append('attempting')
            try:
                flag=ctypes.c_ubyte(1)
                win.checked(handles.dispose(handle,4,ctypes.byref(flag),ctypes.sizeof(flag)))
                rows.append({'path':file['path'],'status':'deleted','bytes':file['bytes']})
            except OSError as exc:
                rows.append({'path':file['path'],'status':'failed','reason':str(exc),'bytes':0})
            append(rows[-1]['status'])
    return rows


def free_space(volume):
    try:
        return shutil.disk_usage(volume).free
    except OSError:
        return None


def delta(start,end):
    return end-start if start is not None and end is not None else None


def receipt(plan,directory,status,reason,items,before,after,c_delta):
    deleted=[r for r in items if r['status']=='deleted']
    total=sum(r['bytes'] for r in deleted)
    log=directory/('result-'+secrets.token_hex(6)+'.json')
    result={'status':status,'package':plan['package'],'ruleId':RULE_ID,'deleted':len(deleted),
            'skipped':len(plan['files'])-len(deleted),'deletedLogicalBytes':total,
            'volumeFreeDeltaBytes':delta(before,after),'volumeRoot':Path(plan['environment']['cache']).anchor,
            'systemDriveFreeDeltaBytes':c_delta,'items':items,'reason':reason,'receipt':str(log),'warnings':[],
            'journal':str(directory/'attempts.jsonl') if (directory/'attempts.jsonl').exists() else None}
    try:
        write_new(log,encode(result))
    except OSError:
        result['receipt']=None
        result['warnings'].append('逐项回执文件写入失败，请保存本次输出的文件和结果。')
    try:
        care_state.record_event(status,'development','pip wheel · '+plan['package'],reason,
                                scope=plan['environment']['cache'],logical_bytes=total,
                                volume_delta=c_delta,result_path=result['receipt'],items=items)
    except (OSError,ValueError,sqlite3.Error):
        result['warnings'].append('统一清理历史暂时无法写入，当前返回值保留实际处理结果。')
    return result


def execute(plan_id):
    if not isinstance(plan_id,str) or not re.fullmatch('[a-f0-9]{32}',plan_id):
        raise ValueError('无效计划编号')
    directory=store()/plan_id
    handles=win.WindowsHandles()
    with handles.directory(directory):
        if os.path.lexists(directory/'plan.used'):
            raise ValueError('计划已使用，请重新预览')
        sealed=directory/'plan.sealed'
        original=handles.read_private(sealed)
        plan=json.loads(win.crypt(original,False))
        fresh(plan,plan_id)
        review=directory/'review.json'
        if handles.read_private(review)!=encode(public_plan(plan)):
            raise ValueError('审阅清单已变化')
        confirm=terminal_confirm(plan,review)
        volume=Path(plan['environment']['cache']).anchor
        before=free_space(volume)
        c_before=before if volume.upper()=='C:\\' else free_space('C:\\')
        fresh(plan,plan_id)
        if handles.read_private(review)!=encode(public_plan(plan)):
            raise ValueError('确认期间清单已变化')
        os.rename(sealed,directory/'plan.used')
        if handles.read_private(directory/'plan.used')!=original:
            raise ValueError('计划身份变化，请重新预览')
        if not confirm:
            return receipt(plan,directory,'cancelled','用户取消了本次处理。',[],before,before,0)
        rows=[]
        try:
            with care_state.protected_changes() as prefs, (directory/'attempts.jsonl').open('x',encoding='utf-8') as journal:
                apply_plan(plan,handles,prefs,rows,journal)
            done=all(r['status']=='deleted' for r in rows)
            status,reason=('finished','已处理所选包的全部已核验 wheel。') if done else ('partial','部分文件在处理时失败。')
        except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
            status,reason='partial',str(exc)
            recorded={r['path'] for r in rows}
            rows.extend({'path':f['path'],'status':'skipped','reason':reason,'bytes':0}
                        for f in plan['files'] if f['path'] not in recorded)
        after=free_space(volume)
        c_after=after if volume.upper()=='C:\\' else free_space('C:\\')
        return receipt(plan,directory,status,reason,rows,before,after,delta(c_before,c_after))


def menu():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError('pip 专清菜单需要本机交互终端')
    python=input('请输入已有虚拟环境 Scripts\\python.exe 的完整路径\n> ').strip().strip('"')
    listing=list_packages(python)
    print(f"pip {listing['pipVersion']}，缓存 {listing['cache']}")
    for group in listing['packages']:
        print(group['name'],group['count'],'个 wheel，',group['logicalBytes'],'B')
    name=input('输入要预览的精确包名，按回车返回\n> ').strip()
    if not name:
        return 0
    result=preview(python,name)
    if result['status']=='awaiting-user':
        result=execute(result['planId'])
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser(description='按已选 Python 虚拟环境和精确包名核对 wheel 缓存')
    commands=parser.add_subparsers(dest='operation',required=True)
    commands.add_parser('menu')
    commands.add_parser('list').add_argument('--python',required=True)
    p=commands.add_parser('preview'); p.add_argument('--python',required=True); p.add_argument('--package',required=True)
    commands.add_parser('execute').add_argument('--plan-id',required=True)
    args=parser.parse_args(argv)
    try:
        if args.operation=='menu':
            return menu()
        if args.operation=='list':
            result=list_packages(args.python)
        elif args.operation=='preview':
            result=preview(args.python,args.package)
        else:
            result=execute(args.plan_id)
        print(json.dumps(result,ensure_ascii=False))
        return 2 if result['status']=='partial' else 0
    except (OSError,ValueError,RuntimeError,KeyError,EOFError) as exc:
        print(json.dumps({'error':str(exc)},ensure_ascii=False),file=sys.stderr)
        return 1
