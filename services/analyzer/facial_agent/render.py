"""企业术前案例风格：贴合部位的白色虚线/圈线，侧边标签与分离引线。"""
import math
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont, ImageOps


class RenderError(RuntimeError):
    pass


def layout_labels(items, image_size, font):
    """按目标高度排序排布标签；空间不足时扩展留白，不压缩或遮挡原始人脸。"""
    w,h=image_size
    measure=ImageDraw.Draw(Image.new('RGB',(1,1)))
    left,top,right,bottom=items[0]['face_bbox']
    text_boxes=[measure.textbbox((0,0),item['title'],font=font) for item in items]
    label_w=max(box[2]-box[0] for box in text_boxes)+20
    label_h=max(box[3]-box[1] for box in text_boxes)+12
    gap=10
    pad=12
    gutter=label_w+gap+pad
    extra_left=max(0,math.ceil(gutter-left))
    extra_right=max(0,math.ceil(gutter-(w-right)))
    groups={'image_left':[],'image_right':[]}
    # 中线部位交错分配到较空的一侧，避免同侧标签过密。
    for i,item in enumerate(items):
        side=item['side']
        if side=='center':
            side=min(groups,key=lambda key:len(groups[key]))
        path=item['path']
        anchor=min(path,key=lambda p:p[0]) if side=='image_left' else max(path,key=lambda p:p[0])
        groups[side].append({'index':i,'anchor':anchor,'side':side,'text_bbox':text_boxes[i]})
    count=max(map(len,groups.values()))
    canvas_h=max(h,count*(label_h+gap)+2*pad)
    dy=(canvas_h-h)//2
    labels=[]
    for side,group in groups.items():
        group.sort(key=lambda row:row['anchor'][1])
        centers=[]
        for row in group:
            preferred=row['anchor'][1]+dy
            centers.append(max(preferred,centers[-1]+label_h+gap if centers else pad+label_h/2))
        if centers:
            centers[-1]=min(centers[-1],canvas_h-pad-label_h/2)
            for i in range(len(centers)-2,-1,-1):
                centers[i]=min(centers[i],centers[i+1]-label_h-gap)
        for row,cy in zip(group,centers):
            x=left+extra_left-gutter if side=='image_left' else right+extra_left+gap+pad
            rect=[x,cy-label_h/2,x+label_w,cy+label_h/2]
            ax,ay=row['anchor'];anchor=(ax+extra_left,ay+dy)
            edge=rect[2] if side=='image_left' else rect[0]
            rail=left+extra_left-pad if side=='image_left' else right+extra_left+pad
            row.update(rect=rect,leader=[(edge,cy),(rail,anchor[1]),anchor])
            labels.append(row)
    return (w+extra_left+extra_right,canvas_h),(extra_left,dy),labels


def dashed_path(draw, points, width, dash=6, gap=4):
    remaining=float(dash)
    drawing=True
    for a,b in zip(points,points[1:]):
        length=math.dist(a,b)
        if length<1e-8:
            continue
        position=0.0
        while position < length-1e-8:
            step=min(remaining,length-position)
            start=(a[0]+(b[0]-a[0])*position/length,a[1]+(b[1]-a[1])*position/length)
            end=(a[0]+(b[0]-a[0])*(position+step)/length,a[1]+(b[1]-a[1])*(position+step)/length)
            if drawing:
                draw.line([start,end],fill='white',width=width)
            position+=step
            remaining-=step
            if remaining<1e-8:
                drawing=not drawing
                remaining=float(dash if drawing else gap)


def facial_mark_render(image_bytes: bytes, item_boxes: list[dict], font_path: str) -> bytes:
    try:
        with Image.open(BytesIO(image_bytes)) as raw:
            original=ImageOps.exif_transpose(raw).convert('RGB')
        w,h=original.size
        if not item_boxes:
            output=BytesIO();original.save(output,format='JPEG',quality=90)
            return output.getvalue()
        for item in item_boxes:
            if len(item['path'])<2 or any(len(p)!=2 or not all(type(v) in (int,float) and math.isfinite(v) for v in p) or not (0<=p[0]<=w and 0<=p[1]<=h) for p in item['path']):
                raise ValueError('标注轮廓超出图片范围或数据无效')
            if item['side'] not in ('image_left','image_right','center'):
                raise ValueError('标注方向无效')
        face_width=item_boxes[0]['face_bbox'][2]-item_boxes[0]['face_bbox'][0]
        font=ImageFont.truetype(font_path,max(12,min(24,round(face_width/17))))
        size,offset,labels=layout_labels(item_boxes,original.size,font)
        canvas=Image.new('RGB',size,(55,61,57))
        canvas.paste(original,offset)
        draw=ImageDraw.Draw(canvas)
        ox,oy=offset
        width=max(1,round(face_width/180))
        # 引线在标签栏与人脸外缘之间有序连接，不穿过人脸中部。
        for label in labels:
            draw.line(label['leader'],fill='white',width=1)
        for item in item_boxes:
            path=[(x+ox,y+oy) for x,y in item['path']]
            dashed_path(draw,path,width,dash=max(4,width*3),gap=max(3,width*2))
            if item['arrow']:
                end=path[-1]
                previous=next((p for p in reversed(path[:-1]) if math.dist(p,end)>3),path[0])
                angle=math.atan2(end[1]-previous[1],end[0]-previous[0])
                length=max(6,width*4)
                triangle=[end]+[(end[0]-length*math.cos(angle+d),end[1]-length*math.sin(angle+d)) for d in (-.42,.42)]
                draw.polygon(triangle,fill='white')
        for label in labels:
            rect=label['rect'];bbox=label['text_bbox'];item=item_boxes[label['index']]
            draw.rectangle(rect,fill='white')
            draw.text((rect[0]+10-bbox[0],rect[1]+6-bbox[1]),item['title'],font=font,fill='black')
        output=BytesIO();canvas.save(output,format='JPEG',quality=90)
        return output.getvalue()
    except Exception as exc:
        raise RenderError(f'绘图失败：{exc}') from exc
