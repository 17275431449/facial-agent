"""本地人脸关键点与企业标注候选区域；坐标始终对应方向校正后的原图。"""

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from threading import Lock
import numpy as np

ASSET_DIR = Path(__file__).parent / 'assets'


@dataclass
class FaceGeometry:
    size: tuple[int, int]
    status: str
    note: str
    regions: dict = field(default_factory=dict)
    face_bbox: list[float] = field(default_factory=list)


def smooth_curve(points, closed=False, samples=12):
    """将关键点控制路径转为平滑曲线，保留端点并防止曲线越过控制点包围范围。"""
    points = np.asarray(points, dtype=float)
    if closed and np.allclose(points[0], points[-1]):
        points = points[:-1]
    if len(points) < 2:
        raise ValueError('曲线至少需要两个控制点')
    padded = np.vstack([points[-1], points, points[0], points[1]]) if closed else np.vstack([points[0], points, points[-1]])
    result = []
    for i in range(1, len(padded)-2):
        p0,p1,p2,p3 = padded[i-1:i+3]
        for t in np.linspace(0, 1, samples, endpoint=False):
            point = .5*((2*p1)+(-p0+p2)*t+(2*p0-5*p1+4*p2-p3)*t*t+(-p0+3*p1-3*p2+p3)*t*t*t)
            result.append(np.clip(point, points.min(axis=0), points.max(axis=0)).tolist())
    result.append((points[0] if closed else points[-1]).tolist())
    return result


def build_regions(points, size):
    """按五官锚点生成曲线/圈线；这些范围表示部位，不构成缺陷判断。"""
    p = np.asarray(points, dtype=float)
    if p.shape[0] < 468 or p.shape[1] != 2 or not np.isfinite(p).all():
        raise ValueError('人脸关键点数据不完整')
    w,h = size
    left_eye, right_eye = (p[33]+p[133])/2, (p[263]+p[362])/2
    u = right_eye-left_eye
    if np.linalg.norm(u) < 10:
        raise ValueError('人脸尺寸不足以准确标注')
    u /= np.linalg.norm(u)
    v = np.array([-u[1], u[0]])
    if np.dot(p[152]-p[168],v) <= 0:
        raise ValueError('人脸朝向不适合标注')
    fw = np.linalg.norm(p[454]-p[234])
    fh = np.linalg.norm(p[152]-p[10])
    if min(fw,fh) < 60:
        raise ValueError('面部过小，请上传更清晰的近照')
    def off(point, x=0, y=0):
        return point+u*x*fw+v*y*fh
    def ellipse(center, rx, ry):
        return [(center+u*math.cos(t)*rx*fw+v*math.sin(t)*ry*fh).tolist() for t in np.linspace(0,2*math.pi,73)]
    rules = json.loads((ASSET_DIR/'annotation_rules.json').read_text(encoding='utf-8'))['rules']
    result = {}
    face_bbox = [float(p[:,0].min()), float(p[:,1].min()), float(p[:,0].max()), float(p[:,1].max())]
    def add(key, side, controls=None, *, path=None):
        rule=rules[key]
        curve = path if path is not None else smooth_curve(controls, rule['closed'])
        coords=np.asarray(curve)
        # 无法落在原图内的部位不建立候选，不能把截断坐标当成可靠定位。
        if (coords[:,0]<0).any() or (coords[:,0]>w).any() or (coords[:,1]<0).any() or (coords[:,1]>h).any():
            return
        rid=f'{key}_{side}'
        result[rid]={'region_id':rid,'area':rule['area'],'side':side,'path':curve,
                     'closed':rule['closed'],'arrow':rule['arrow'],'rule_source':rule['source'],
                     'bbox':[float(coords[:,0].min()),float(coords[:,1].min()),float(coords[:,0].max()),float(coords[:,1].max())],
                     'face_bbox':face_bbox}
    eye_widths=[np.linalg.norm(p[133]-p[33]),np.linalg.norm(p[263]-p[362])]
    for side,sign,outer,inner,lower,middle,upper,brow,ala,base,corner,cheek in [
        ('image_left',-1,33,133,145,153,159,[70,63,105,66,107],48,98,61,205),
        ('image_right',1,263,362,374,380,386,[300,293,334,296,336],278,327,291,425),
    ]:
        ei=0 if sign<0 else 1
        # 侧脸远侧眼宽显著压缩时，不画被遮挡侧的区域。
        if eye_widths[ei] < max(eye_widths)*.45:
            continue
        add('tear',side,[off(p[inner],y=.018),off(p[middle],y=.045),off(p[lower],y=.055)])
        add('cheek',side,[off((p[lower]+p[cheek])/2,sign*.06),off(p[cheek],sign*.025,y=.035),off(p[cheek],y=.08)])
        add('nose_base',side,path=ellipse(off(p[base],sign*.018,y=.018),.045,.025))
        add('nasolabial',side,[off(p[ala],sign*.025),off((p[ala]+p[corner])/2,sign*.05),off(p[corner],sign*.04,y=.015)])
        add('marionette',side,[off(p[corner],sign*.015,y=.015),off(p[corner],sign*.035,y=.065),off(p[corner],sign*.015,y=.12)])
        add('mouth_pouch',side,path=ellipse(off(p[corner],sign*.08,y=.07),.055,.055))
        add('brow',side,[p[i] for i in brow])
        add('double_c',side,[p[brow[-1]],off(p[inner],-sign*.025,y=-.025),off(p[inner],-sign*.03,y=.03)])
        add('upper_socket',side,path=ellipse((p[upper]+p[brow[2]])/2,.10,.03))
        add('upper_lid',side,[off(p[outer],y=-.008),off(p[upper],y=-.014),off(p[inner],y=-.008)])
        add('lower_lid',side,[off(p[inner],y=.009),off(p[lower],y=.018),off(p[outer],y=.009)])
        add('lower_pillar',side,[off(p[17],sign*.08,y=.015),off(p[199],sign*.08,y=-.015)])
    add('jaw','center',[p[i] for i in [132,58,172,136,150,149,176,148,152,377,400,378,379,365,397,288,361]])
    add('philtrum','center',path=ellipse((p[2]+p[0])/2,.035,max(.012,np.linalg.norm(p[2]-p[0])/fh*.43)))
    lip=[p[i] for i in [61,40,37,0,267,270,291,321,314,17,84,91]]
    add('lips','center',lip)
    add('forehead','center',path=ellipse((p[10]+p[9])/2,.23,.09))
    add('nose','center',[p[168],off((p[168]+p[48])/2,-.015),p[48],p[98],p[2],p[327],p[278],off((p[168]+p[278])/2,.015)])
    add('chin','center',path=ellipse((p[17]+p[152])/2,.17,max(.025,np.linalg.norm(p[17]-p[152])/fh*.35)))
    return result,face_bbox


class FaceLocator:
    def __init__(self):
        import mediapipe as mp
        self.mp=mp
        self.lock=Lock()
        model=ASSET_DIR/'face_landmarker.task'
        if not model.is_file():
            raise ValueError('缺少本地人脸关键点模型face_landmarker.task')
        options=mp.tasks.vision.FaceLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(model),delegate=mp.tasks.BaseOptions.Delegate.CPU),
            running_mode=mp.tasks.vision.RunningMode.IMAGE,num_faces=2,
            min_face_detection_confidence=.6,min_face_presence_confidence=.6)
        self.detector=mp.tasks.vision.FaceLandmarker.create_from_options(options)

    def locate(self,image):
        # 单图模式不保留跟踪状态；锁隔离本地服务的并发推理。
        preview=image.copy()
        preview.thumbnail((1600,1600))
        with self.lock:
            result=self.detector.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB,data=np.asarray(preview)))
        if not result.face_landmarks:
            return FaceGeometry(image.size,'no_face','未定位到可靠的人脸关键点，请使用清晰的单人照片。')
        if len(result.face_landmarks)!=1:
            return FaceGeometry(image.size,'multiple_faces','检测到多张人脸，请上传单人照片。')
        points=[[p.x*image.width,p.y*image.height] for p in result.face_landmarks[0]]
        try:
            regions,bbox=build_regions(points,image.size)
        except ValueError as exc:
            return FaceGeometry(image.size,'unclear',str(exc))
        if not regions:
            return FaceGeometry(image.size,'unclear','未能定位完整部位，请使用无遮挡照片。')
        return FaceGeometry(image.size,'usable','已根据本地人脸关键点定位可观察部位。',regions,bbox)

    def close(self):
        with self.lock:
            self.detector.close()
