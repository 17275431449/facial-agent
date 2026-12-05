from io import BytesIO
import json
from pathlib import Path
import unittest
from PIL import Image,ImageFont
from support import KNOWLEDGE_ITEMS
from facial_agent.landmarks import build_regions,ASSET_DIR
from facial_agent.render import layout_labels,facial_mark_render
from support import FixtureLocator


class LandmarkRenderTests(unittest.TestCase):
    def setUp(self):
        self.image=Image.new('RGB',(640,800),'gray')
        self.frame=FixtureLocator().locate(self.image)

    def test_rules_reference_knowledge_with_traceable_sources(self):
        rules=json.loads((ASSET_DIR/'annotation_rules.json').read_text())['rules']
        self.assertEqual({name for r in rules.values() for name in r['reference_items']},set(KNOWLEDGE_ITEMS))
        self.assertTrue(all(r['reference'] and r['source'] in ('case','extension') for r in rules.values()))

    def test_contours_are_in_bounds_and_bilateral(self):
        for region in self.frame.regions.values():
            self.assertGreater(len(region['path']),10)
            for x,y in region['path']:
                self.assertTrue(0<=x<=640 and 0<=y<=800)
            if region['closed']:
                self.assertAlmostEqual(region['path'][0][0],region['path'][-1][0])
                self.assertAlmostEqual(region['path'][0][1],region['path'][-1][1])
        left=self.frame.regions['tear_image_left']['bbox']
        right=self.frame.regions['tear_image_right']['bbox']
        self.assertLess(left[2],right[0])

    def test_dense_labels_do_not_overlap_or_cover_face(self):
        items=[{**r,'title':r['area']} for r in self.frame.regions.values()]
        # 布局测试只依赖文字尺寸，不依赖机器上的中文字体路径。
        font=ImageFont.load_default(size=15)
        size,offset,labels=layout_labels(items,self.image.size,font)
        fx1,_,fx2,_=self.frame.face_bbox;ox,oy=offset
        for i,row in enumerate(labels):
            x1,y1,x2,y2=row['rect']
            self.assertTrue(0<=x1<x2<=size[0] and 0<=y1<y2<=size[1])
            self.assertTrue(x2<=fx1+ox or x1>=fx2+ox)
            for other in labels[i+1:]:
                a,b,c,d=other['rect']
                self.assertFalse(x1<c and x2>a and y1<d and y2>b)

    def test_empty_regions_preserve_image_dimensions(self):
        b=BytesIO();self.image.save(b,'PNG')
        result=facial_mark_render(b.getvalue(),[],'not-needed.ttf')
        with Image.open(BytesIO(result)) as image:
            self.assertEqual(image.size,self.image.size)
            self.assertEqual(image.format,'JPEG')

    def test_rotated_geometry_follows_head(self):
        import numpy as np
        normalized=json.loads((Path(__file__).parent/'fixtures/face_points.json').read_text())['points']
        pts=np.array(normalized)*[640,800]
        pivot=pts.mean(axis=0);angle=.3
        rotation=np.array([[np.cos(angle),-np.sin(angle)],[np.sin(angle),np.cos(angle)]])
        changed=(pts-pivot)@rotation.T+pivot
        regions,_=build_regions(changed,(640,800))
        original=np.array(self.frame.regions['chin_center']['path'])
        expected=(original-pivot)@rotation.T+pivot
        self.assertTrue(np.allclose(regions['chin_center']['path'],expected))
