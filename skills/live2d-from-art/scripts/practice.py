"""给本工具新生成的基础试绑添加独立的练习动作。没有自动设置热键。"""
import argparse, hashlib, json, math, os, sys
from pathlib import Path
sys.dont_write_bytecode=True
import check_package as package


def load(f):return json.loads(f.read_text('utf-8-sig'))

def curve_pack(path, keys, poses, sec=1.0):
    step=round(60*sec);count=step*(len(poses)-1);lines=[]
    for j,name in enumerate(keys):
        seg=[0,poses[0][j]]
        for i in range(1,count+1):
            k=(i-1)//step;s=(i-k*step)/step;t=s*s*s*(10+s*(6*s-15))
            val=poses[k][j]+(poses[k+1][j]-poses[k][j])*t
            seg.extend([0,round(i/60,6),round(val,6)])
        lines.append(dict(Target='Parameter',Id=name,Segments=seg))
    meta=dict(Duration=count/60,Fps=60,Loop=False,AreBeziersRestricted=True,CurveCount=len(lines),TotalSegmentCount=len(lines)*count,
              TotalPointCount=len(lines)*(count+1),UserDataCount=0,TotalUserDataSize=0,FadeInTime=.24,FadeOutTime=.24)
    path.write_text(json.dumps(dict(Version=3,Meta=meta,Curves=lines),allow_nan=False,separators=(',',':')),'utf8')


def generate(root,probe,dest):
    src=root.resolve();out=dest.resolve()
    if os.path.lexists(dest) or out.is_relative_to(src) or out.is_relative_to(Path(__file__).resolve().parent.parent):raise ValueError('需要安装目录、源模型之外的新项目目录')
    ch=package.Check(src,None);ch.run(False)
    if ch.warnings:raise ValueError('请先处理结构警告：'+str(ch.warnings))
    files=[k[0] for k in ch.files.values()];main=next(t for t in files if t.endswith('.model3.json'));model=load(src/main);ref=model['FileReferences']
    if any(x in ref for x in ('Motions','Expressions','Pose')) or any(x.endswith('.vtube.json') for x in files):raise ValueError('只接收未配动作、表情和 VTS 的工作试样；成品请保留原工程')
    info=load(probe)
    if info.get('consistency') is not True or info.get('mocSha256')!=hashlib.sha256((src/ref['Moc']).read_bytes()).hexdigest():raise ValueError('报告不匹配，请使用本次模型的 Core 实测报告')
    par={k['id']:k for k in info['parameters']}
    if len(par)!=info['counts']['parameters'] or any(not math.isfinite(v[k]) for v in par.values() for k in ('min','default','max')):raise ValueError('参数清单不完整')
    jobs=[]
    def queue(name,axes,points,gain=1,sec=1.):
        keys=['Param'+k for k in axes.split()]
        if any(k not in par or k in ch.driven for k in keys):return
        def coord(key,t):
            r=par[key];v=r['default'];lo=r['min'];hi=r['max'];assert lo<=v<=hi
            return v+(hi-v)*gain*t if t>=0 else v+(v-lo)*gain*t
        poses=[[coord(k,t) for k,t in zip(keys,p,strict=True)] for p in points]
        if any(len(set(seq))<2 for seq in zip(*poses)):return
        jobs.append((name,keys,poses,sec))
    queue('StudyNine','AngleX AngleY',[(0,0),(-1,0),(0,0),(1,0),(1,1),(0,1),(-1,1),(-1,0),(-1,-1),(0,-1),(1,-1),(1,0),(0,0)])
    queue('StudyLean','BodyAngleX BodyAngleZ',[(0,0),(-.6,-1),(-.6,-1),(0,0),(.6,1),(.6,1),(0,0)],.8,.8)
    queue('StudyOpposite','AngleX BodyAngleZ',[(0,0),(-1,1),(-1,1),(1,-1),(1,-1),(0,0)],.72,1.05)
    queue('StudyWink','EyeLOpen EyeROpen',[(0,0),(-.5,0),(-1,0),(0,0),(0,-.5),(0,-1),(0,0),(-1,-1),(0,0)],1,.3)
    queue('StudySpeech','MouthOpenY MouthForm',[(0,0),(.26,.15),(.8,.2),(.34,-.72),(.55,.65),(.76,-.54),(0,0)],.86,.4)
    if not jobs:raise ValueError('未找到可用于标准演示的参数组合')
    out.mkdir(parents=True,exist_ok=False);folder=out/'practice';folder.mkdir()
    for f in files:
        if f==main:continue
        p=out/f;p.parent.mkdir(parents=True,exist_ok=True)
        with p.open('xb') as o:o.write((src/f).read_bytes())
    refs=[]
    for name,keys,poses,sec in jobs:
        p=folder/(name+'.motion3.json');curve_pack(p,keys,poses,sec);refs.append({'File':p.relative_to(out).as_posix()})
    ref['Motions']={'Practice':refs};(out/main).write_text(json.dumps(model,ensure_ascii=False,indent=2),'utf8')
    test=package.Check(out,None);test.run(False);print('独立演示（非循环，不含真实追踪）:',', '.join(j[0] for j in jobs));print('请重新生成 VTS 配置单、实测接管与释放，勿将演示设为待机。')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('model',type=Path);p.add_argument('--probe',type=Path,required=True);p.add_argument('--out',type=Path,required=True);o=p.parse_args()
    try:generate(o.model,o.probe,o.out)
    except (ValueError,package.Invalid,TypeError,OSError,KeyError,StopIteration,AssertionError) as e:p.error(str(e) or '输入不符合试绑约定')
