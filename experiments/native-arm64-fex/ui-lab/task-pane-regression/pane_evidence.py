"""Measure exact fill pixels in a declared window region, not across the whole desktop."""
import argparse,json
from PIL import Image,ImageChops

def measure(img,region):
    x0,y0,x1,y1=region
    if not (0<=x0<x1<=img.width and 0<=y0<y1<=img.height):
        raise ValueError('Specify an in-bounds region of the screenshot, x0,y0,x1,y1.')
    w,h=x1-x0,y1-y0
    r,g,b=img.convert('RGB').crop(region).split()
    exact=ImageChops.multiply(ImageChops.multiply(
        r.point(lambda x:255 if x==255 else 0),g.point(lambda x:255 if x==0 else 0)),
        b.point(lambda x:255 if x==255 else 0))
    n=exact.histogram()[255]
    box=exact.getbbox()
    filled_area=0 if box is None else (box[2]-box[0])*(box[3]-box[1])
    return {'pixels':n,'region_pixels':w*h,'fraction':n/(w*h),
            'bounds':None if box is None else [box[0]+x0,box[1]+y0,box[2]+x0,box[3]+y0],
            'solid_fill':n>=1000 and filled_area>0 and n/filled_area>=0.98}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('images',nargs='*')
    p.add_argument('--region',type=lambda x:tuple(map(int,x.split(','))))
    p.add_argument('--test',action='store_true')
    a=p.parse_args()
    if a.test:
        img=Image.new('RGB',(2032,982),(229,229,229))
        img.paste((255,0,255),(1791,134,2014,982))
        assert measure(img,(1791,134,2014,982))=={'pixels':189104,'region_pixels':189104,'fraction':1.0,
                            'bounds':[1791,134,2014,982],'solid_fill':True}
        img.paste((255,0,255),(1700,200,1705,205))
        assert not measure(img,(1630,170,1740,250))['solid_fill']
        assert not measure(img,(0,0,100,100))['solid_fill']
        print('Solid Task Pane fill / small magenta marker / no overlay: 3 passed.')
        return
    if not a.images or not a.region or len(a.region)!=4:p.error('supply image(s) and --region x0,y0,x1,y1')
    report=[]
    for f in a.images:
        with Image.open(f) as im:report.append(measure(im,a.region))
    print(json.dumps(report,indent=2))
if __name__=='__main__':main()
