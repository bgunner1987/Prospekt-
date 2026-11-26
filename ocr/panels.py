"""Generic visible panel candidates, without retailer templates or coordinates.

Contours can also surround packaging or decorations. They are accepted only
when they contain the assigned text and all prices of one offer, but no price
anchor belonging to another offer. Failure falls back to the price layout.
"""
import cv2
import numpy as np


def visible_panels(image):
    width,height=image.size;candidates=[]
    for target,blur,low,high,closing in [(600,9,7,21,3),(900,11,8,28,5),(1000,5,18,55,7)]:
        scale=min(1,target/width);w=round(width*scale);h=round(height*scale)
        gray=cv2.cvtColor(np.array(image.resize((w,h))),cv2.COLOR_RGB2GRAY)
        gray=cv2.GaussianBlur(gray,(blur,blur),0)
        edges=cv2.Canny(gray,low,high)
        edges=cv2.morphologyEx(edges,cv2.MORPH_CLOSE,np.ones((closing,closing),np.uint8))
        contours,_=cv2.findContours(edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x,y,bw,bh=cv2.boundingRect(contour);ratio=cv2.contourArea(contour)/max(1,bw*bh)
            if bw<w*.19 or bh<h*.10 or bw*bh>w*h*.98 or ratio<.82:continue
            polygon=cv2.approxPolyDP(contour,.018*cv2.arcLength(contour,True),True)
            if len(polygon)>8:continue
            box=[max(0,round(x/scale)),max(0,round(y/scale)),
                 min(width,round((x+bw)/scale)),min(height,round((y+bh)/scale))]
            if any(sum(abs(a-b) for a,b in zip(box,p['box']))<width*.03 for p in candidates):continue
            candidates.append({'box':box,'rectangularity':round(ratio,3),'scale_width':w})
    return candidates


def select_panel(panels,offer,all_anchors):
    def inside(box,item):
        # Small contour rounding error is allowed; the returned crop still
        # expands to retain every measured text/price box.
        b=item['box'];tol=min(box[2]-box[0],box[3]-box[1])*.02
        return b[0]>=box[0]-tol and b[1]>=box[1]-tol and b[2]<=box[2]+tol and b[3]<=box[3]+tol
    own={p['id'] for p in offer['prices']};choices=[]
    required=offer['prices']+offer['descriptions']
    for panel in panels:
        box=panel['box']
        if not all(inside(box,t) for t in required):continue
        if any(p['id'] not in own and box[0]<(p['box'][0]+p['box'][2])/2<box[2] and
               box[1]<(p['box'][1]+p['box'][3])/2<box[3] for p in all_anchors):continue
        # A panel containing only a price label is not the offer region.
        scope=offer['content_box']
        if not (scope[0]>=box[0]-.02*(box[2]-box[0]) and scope[1]>=box[1]-.02*(box[3]-box[1]) and
                scope[2]<=box[2]+.02*(box[2]-box[0]) and scope[3]<=box[3]+.02*(box[3]-box[1])):continue
        choices.append(panel)
    return min(choices,key=lambda p:(p['box'][2]-p['box'][0])*(p['box'][3]-p['box'][1])) if choices else None
