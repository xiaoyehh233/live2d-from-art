"""有轮廓的单幅 RGBA → 同画布独立试绑分件。只做像素归属、遮挡延边和检查图。"""
from __future__ import annotations
import argparse, hashlib, json, os, re, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy.ndimage import distance_transform_edt


def digest(f):
    with f.open('rb') as handle:
        h=hashlib.sha256()
        for chunk in iter(lambda: handle.read(1<<20), b''): h.update(chunk)
        return h.hexdigest()


def choice(rings,size):
    w,h=size
    if not isinstance(rings,list) or not rings: raise ValueError('缺少多边形列表')
    mask=Image.new('1',size)
    for poly in rings:
        p=np.asarray(poly,float)
        if (p.ndim!=2 or p.shape[1]!=2 or len(p)<3 or not np.isfinite(p).all()
            or np.any(p<0) or np.any(p>[w,h])): raise ValueError('需要画布范围内、至少三个点的像素多边形')
        ImageDraw.Draw(mask).polygon([tuple(x) for x in p],fill=1)
    return np.array(mask,dtype=bool)


def read_plan(args):
    cfg=json.loads(args.plan.read_text('utf-8-sig'))
    if not isinstance(cfg,dict) or not isinstance(cfg.get('layers'),list) or not 2<=len(cfg['layers'])<=256:
        raise ValueError('按从底到顶给出 2–256 个真实部件')
    if os.path.lexists(args.out): raise ValueError('拒绝覆盖旧目录，请用新输出目录')
    with Image.open(args.source) as im:
        if im.is_animated or list(im.size)!=cfg.get('size') or im.width*im.height>24_000_000:
            raise ValueError('检查源图：需与 size 一致，静态、最多 2400 万像素。请用 intake 的单幅 source.png')
        src=np.array(im.convert('RGBA'))
    dims=im.size
    if cfg.get('source_sha256') and cfg['source_sha256']!=digest(args.source):raise ValueError('源图与轮廓记录的 SHA-256 不符')
    alpha=src[:,:,3]
    if cfg.get('silhouette') is not None:
        sil=cfg['silhouette']
        if isinstance(sil, list) and sil and isinstance(sil[0],list) and sil[0] and isinstance(sil[0][0],(float,int)):sil=[sil]
        skin=choice(sil,dims)
        if cfg.get('holes'):skin &= ~choice(cfg['holes'],dims)
        alpha=np.where(skin,alpha,0).astype('uint8')
    elif cfg.get('holes'):
        alpha=np.where(choice(cfg['holes'],dims),0,alpha).astype('uint8')
    if not alpha.any() or alpha.min()!=0:raise ValueError('源图无有效透明轮廓；请先描外轮廓，勿直接按白色抠图')
    src[:,:,3]=alpha
    names=[];owner=np.full(alpha.shape,-1,np.int16)
    for i,row in enumerate(cfg['layers']):
        name=row['name'];radius=row.get('overlap',0)
        if not re.fullmatch(r'[\w -]{1,60}',name) or not name.strip() or name.casefold() in names:raise ValueError('部件名只用文字、数字、空格、下划线、连字符，且不能重复：'+str(name))
        names.append(name.casefold())
        if type(radius) is not int or not 0<=radius<=max(128,round(max(dims)*.1)):raise ValueError('overlap 应为较小的非负整数像素')
        if i==0 and 'polygons' not in row: mask=alpha>0
        else:mask=choice(row.get('polygons'),dims)&(alpha>0)
        if row.get('subtract'):mask &= ~choice(row['subtract'],dims)
        owner[mask]=i
    if ((owner==-1)&(alpha>0)).any():raise ValueError('有可见像素未分件。给底层加兜底或修正多边形')
    for i,q in enumerate(cfg['layers']):
        if not (owner==i).any():raise ValueError('完全不可见的分件请改为单独的补绘层，或复核层序：'+q['name'])
        if q.get('under'):choice(q['under'],dims)
        if 'complete' in q and not isinstance(q['complete'],bool):raise ValueError('complete 必须为布尔型')
        if q.get('complete') and not q.get('polygons'):raise ValueError('complete 需要明确 polygons')
    return cfg,src,owner


def build(args):
    cfg,src,owner=read_plan(args);out=args.out;layers=out/'layers';layers.mkdir(parents=True,exist_ok=False)
    w,h=dims=tuple(cfg['size']);comp=Image.new('RGBA',dims);audit=Image.new('RGB',dims,'#332b40')
    records=[];colors=['#CF6E8A','#E5B657','#607EA9','#6CAD9C','#96709B','#E5956F','#54868B','#CE97C2']
    for i,row in enumerate(cfg['layers']):
        fname='%03d_%s.png'%(i+1,row['name'].strip());radius=int(row.get('overlap',0));visible=owner==i
        audit.paste(colors[i%len(colors)],(0,0,w,h),Image.fromarray(visible))
        # 待补点只允许落在有完整遮挡的前件底下。不会向角色外轮廓增粗或制造半透明白边。
        under=(owner>i)&(src[:,:,3]==255)
        extra=choice(row['under'],dims)&under if row.get('under') else None
        # A declared white-of-eye area is not a doughnut. Complete all
        # hidden support INSIDE its outline before an iris uses it as a mask.
        patch_rgb=row.get('under_rgb')
        if patch_rgb is not None and (not isinstance(patch_rgb,list) or len(patch_rgb)!=3 or not all(type(c) is int and 0<=c<=255 for c in patch_rgb)):
            raise ValueError('under_rgb 应是 0..255 的三个整数')
        if row.get('complete', bool(re.search(r'(?:eye[_ -]*white|眼白)',row['name'],re.I))):
            if not row.get('polygons'):raise ValueError('complete 需要明确 polygons')
            area=choice(row['polygons'],dims)&under
            if row.get('subtract'):area &= ~choice(row['subtract'],dims)
            extra=area if extra is None else (area|extra)
        box=Image.fromarray(visible | extra if extra is not None else visible).getbbox()
        x,y,r,b=box;x=max(x-radius,0);y=max(y-radius,0);r=min(w,r+radius);b=min(h,b+radius);crop=np.s_[y:b,x:r]
        vis=visible[crop];rgba=np.zeros_like(src);rgba[visible]=src[visible];fill=0
        if (radius or extra is not None) and under[crop].any():
            samples=vis&(src[crop][:,:,3]>=192)
            if not samples.any():samples=vis
            distance,ix=distance_transform_edt(~samples,return_indices=True)
            hidden=under[crop]&((distance<=radius)|(extra[crop] if extra is not None else False));fill=int(hidden.sum())
            if fill:
                patch=src[crop][ix[0],ix[1],:3]
                # 只软化遮挡深处的延边，不改一笔原图可见线稿。需逐层修正色块与笔触。
                if max(radius, int(distance[hidden].max()))>2:
                    soft=np.asarray(Image.fromarray(patch).filter(ImageFilter.GaussianBlur(min(5,max(1,radius*.3)))))
                    deep=hidden&(distance>2);patch[deep]=soft[deep]
                rgba[crop][hidden,:3]=patch[hidden] if patch_rgb is None else patch_rgb;rgba[crop][hidden,3]=255
        part=Image.fromarray(rgba);part.save(layers/fname);comp.alpha_composite(part)
        records.append(dict(file=fname,box=part.getbbox(),visible_px=int(visible.sum()),extended_px=fill,needs_repaint=bool(fill),sha256=digest(layers/fname)))
    # Isolate alpha from hidden RGB. Check both paper backgrounds, not black only.
    target=Image.fromarray(src);diff=0
    for suffix,bg in [('dark','#30283d'),('light','#fff8f5')]:
        a=Image.new('RGB',dims,bg);a.paste(comp,mask=comp.getchannel('A'));a.save(out/(suffix+'.png'))
        b=Image.new('RGB',dims,bg);b.paste(target,mask=target.getchannel('A'))
        diff=max(diff,int(np.abs(np.asarray(a,dtype='i2')-np.asarray(b,dtype='i2')).max()))
    audit.save(out/'ownership.png');comp.save(out/'neutral.png')
    log=dict(stage='rough_cut_not_final_art',source_sha256=digest(args.source),plan_sha256=digest(args.plan),size=[w,h],neutral_max_channel_error=diff,layers=records)
    (out/'cut_report.json').write_text(json.dumps(log,ensure_ascii=False,indent=2),'utf8')
    print(f'粗分件 {len(records)} 层；中性态黑白底最大色差 {diff}/255；需检查所有遮挡与边缘，延边不是原画补全。')
    if diff:raise ValueError('中性态不一致，不可继续交付')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('source',type=Path);ap.add_argument('--plan',type=Path,required=True);ap.add_argument('--out',type=Path,required=True)
    try:build(ap.parse_args())
    except (ValueError,TypeError,KeyError,OSError,AttributeError,OverflowError,Image.DecompressionBombError) as e:ap.error(str(e))

