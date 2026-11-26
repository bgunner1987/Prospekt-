import hashlib
import json
from pathlib import Path
import numpy as np
from rapidocr import RapidOCR, OCRVersion, LangRec

MODEL_HASHES={
 'ch_PP-OCRv5_mobile_det.onnx':'4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae',
 'latin_PP-OCRv5_rec_mobile_infer.onnx':'b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a',
 'ch_ppocr_mobile_v2.0_cls_infer.onnx':'e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c'}


def make_engine(root):
    import cv2
    cv2.setNumThreads(2)
    model=root/'models'
    for name,sha in MODEL_HASHES.items():
        if hashlib.sha256((model/name).read_bytes()).hexdigest()!=sha:
            raise ValueError('Modelldatei beschädigt: '+name)
    return RapidOCR(params={
      'Det.ocr_version':OCRVersion.PPOCRV5,'Rec.ocr_version':OCRVersion.PPOCRV5,
      'Rec.lang_type':LangRec.LATIN,
      'Det.model_path':str(model/'ch_PP-OCRv5_mobile_det.onnx'),
      'Rec.model_path':str(model/'latin_PP-OCRv5_rec_mobile_infer.onnx'),
      'Cls.model_path':str(model/'ch_ppocr_mobile_v2.0_cls_infer.onnx'),
      'Global.font_path':str(model/'DejaVuSans.ttf'),
      'Det.limit_type':'max','Det.limit_side_len':1600,
      'Global.max_side_len':5000,'Global.use_cls':False,
      'EngineConfig.onnxruntime.intra_op_num_threads':2,
      'EngineConfig.onnxruntime.inter_op_num_threads':1})


def read_page(engine,image,cache,source_sha,progress):
    w,h=image.size
    views=[(0,0,w,h)]+[(round(x*w),round(y*h),min(w,round((x+.62)*w)),min(h,round((y+.42)*h)))
                        for y in (0,.29,.58) for x in (0,.38)]
    cache.mkdir(parents=True,exist_ok=True);all_lines=[]
    for i,box in enumerate(views):
        progress(i,len(views))
        path=cache/(str(i)+'.json')
        if path.exists():
            data=json.loads(path.read_text())
            if data.get('source_sha256')!=source_sha or data.get('view_box')!=list(box):
                raise ValueError('Zwischenspeicher passt nicht zur Originalseite.')
            all_lines+=data['lines'];continue
        available=next((int(l.split()[1])//1024 for l in Path('/proc/meminfo').read_text().splitlines()
                        if l.startswith('MemAvailable:')),10000)
        if available<256:raise RuntimeError('Zu wenig freier RAM. Gespeicherte Teilbereiche bleiben erhalten.')
        result=engine(np.array(image.crop(box)),use_cls=False,text_score=.35,box_thresh=.4)
        lines=[]
        if result.boxes is not None:
            for polygon,text,score in zip(result.boxes,result.txts,result.scores):
                b=polygon.tolist()
                lines.append({'box':[min(v[0] for v in b)+box[0],min(v[1] for v in b)+box[1],
                                     max(v[0] for v in b)+box[0],max(v[1] for v in b)+box[1]],
                              'text':text,'score':float(score),'view':i,'view_box':list(box)})
        temp=path.with_suffix('.tmp')
        temp.write_text(json.dumps({'source_sha256':source_sha,'view_box':list(box),'lines':lines},ensure_ascii=False))
        temp.replace(path);all_lines+=lines
    progress(len(views),len(views))
    return all_lines
