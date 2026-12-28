"""Start a read-only source intake; optionally re-run with reviewed outlines or layers for a trial rig."""
from __future__ import annotations
import argparse, json, os, shutil, subprocess, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent

def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))

def run(args):
    target=args.out.resolve();source=args.source.resolve()
    if os.path.lexists(args.out) or source.is_dir() and target.is_relative_to(source):
        raise ValueError('输出应为输入目录外尚不存在的目录')
    if target.is_relative_to(HERE.parent): raise ValueError('请在项目目录下工作，不要写入 Skill 安装目录')
    if args.core and (not args.core.is_file() or not shutil.which('node')):raise ValueError('请确认可信 Core 路径和 Node.js')
    if args.map and not args.core:raise ValueError('--map 需要 --core')
    if args.plan and not args.plan.is_file():raise ValueError('找不到轮廓文件')
    target.mkdir(parents=True,exist_ok=False)
    report={'stage':'intake','source_type':'layers' if source.is_dir() else 'image','core_checked':False,'rendered':False,'review':[]}
    def call(tool,*more):
        cmd=([sys.executable,'-B','-X','utf8',HERE/tool] if tool.endswith('.py') else ['node',HERE/tool]);subprocess.run([str(x) for x in cmd+list(more)],check=True)
    try:
        raw=target/'01_input';qa=target/'review';qa.mkdir()
        call('intake.py',source,'--out',raw,*(['--crop',args.crop] if args.crop else []))
        layers=raw/'layers'
        if args.plan:
            if layers.exists():raise ValueError('已有真实图层时请直接检查它们，避免重新切合成图')
            report['stage']='cut';cut=target/'02_cut';call('cut_layers.py',raw/'source.png','--plan',args.plan.resolve(),'--out',cut);layers=cut/'layers'
            shutil.copyfile(args.plan,qa/'cut.json');report['review'].append('延边用于试移。检查真实轮廓、眼白、脸底、颈部与衣服；不要把近邻像素当作完成补画。')
        if not layers.exists() or len(list(layers.glob('*.png')))<2:
            report['stage']='needs_outlines';report['review'].append('请模型看 source.png，建立 cut.json，或准备真实分层。下一次使用新的输出目录。');return
        report['stage']='layers_for_review'
        if not args.trial:report['review'].append('确认层序、遮挡和中性态后，用 --trial 及新的目录试绑。');return
        model=target/'Trial';report['stage']='building'
        call('build_base.py',layers,'--out',model,'--stable-rig','--padding',args.padding,*(['--exporter',args.exporter.resolve()] if args.exporter else []))
        call('check_package.py',model,'--report',qa/'package.json');report['structure_checked']=True
        call('vts_plan.py',model,'--out',qa/'vts');report['vts_suggestions']=read(qa/'vts/vts_plan.json')['summary']
        report['review'].extend(read(qa/'package.json')['warnings'])
        report['review'].append('面捕计划不是可导入配置。模型是试绑，不含角色特定的精修、表情和装配动作。')
        if not args.core:
            report['stage']='trial_without_core';report['review'].append('未验证模型能否加载。用自备 Core 检查并渲染。');return
        report['stage']='core';call('probe.cjs',model,'--core',args.core.resolve(),'--out',qa/'probe.json',*(['--map',args.map.resolve()] if args.map else []));probe=read(qa/'probe.json');report['core_checked']=probe['consistency'];report['counts']=probe['counts'];report['coverage']={k:q['status'] for k,q in probe['groups'].items()}
        if args.map is None:report['review'].append('未指定检查网格。先读 probe.json 的 drawables，再按真实 ID 提供 --map 复测。')
        if not args.no_grid and probe['tests']['nine']['compared']==8:
            report['stage']='grid';call('render_grid.py',model,'--core',args.core.resolve(),'--out',qa/'nine.png');report['rendered']=True
        else:report['review'].append('未作九向渲染：已跳过，或缺少可用头轴。')
        report['stage']='trial_for_review'
    except Exception:
        report['failed_at']=report['stage'];report['stage']='incomplete';raise
    finally:
        (target/'stage.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
        print('进度：',report['stage'],'  清单：',target/'stage.json')
        for message in report['review']:print('·',message)

if __name__=='__main__':
    a=argparse.ArgumentParser(description='从单图 / PSD / 同画布透明 PNG 开始。默认不构建；--trial 可用真实图层或 --plan 已标轮廓试绑。')
    a.add_argument('source',type=Path);a.add_argument('--out',type=Path,required=True);a.add_argument('--crop');a.add_argument('--plan',type=Path,help='以裁后画布为基准的 cut.json');a.add_argument('--trial',action='store_true');a.add_argument('--padding',default='0',help='试绑每侧透明留白的像素数');a.add_argument('--core',type=Path,help='外部可信的 Cubism Core JS');a.add_argument('--map',type=Path);a.add_argument('--no-grid',action='store_true');a.add_argument('--exporter',type=Path,help='仅覆盖随包 MIT 导出模块时使用')
    try:run(a.parse_args())
    except (ValueError,OSError,subprocess.CalledProcessError,KeyError) as exc:sys.exit('未完成：'+str(exc))
