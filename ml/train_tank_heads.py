"""Train a two-channel head heatmap for the four-fish front view."""
from pathlib import Path
import cv2
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
from safetensors.torch import save_file

ROOT = Path(__file__).parent.parent
DATA = ROOT / "data/camera_check"
MODEL = ROOT / "ml/models/tank_heads.safetensors"

# Visible head centres, grey first then orange after a negative x.
# Recorded contact sheet uses the 520x220 crop at (50,180), scaled by .65.
CLIP = {
    60: [(18,128),(100,113),(142,116)],
    105: [(18,128),(94,113),(135,111),(-185,116)],
    150: [(39,86),(58,69),(-198,81)],
    195: [(39,70),(93,49),(-186,75)],
    240: [(42,61),(173,51),(175,66)],
    285: [(48,49),(111,46),(-194,52)],
    330: [(55,58),(126,52),(-184,61)],
    375: [(62,75),(137,63),(-181,70)],
    420: [(61,76),(140,72),(-181,73)],
    510: [(57,79),(137,72),(-184,73)],
    555: [(60,78),(152,75),(-219,75)],
    600: [(57,77),(150,73),(265,72),(-230,75)],
    645: [(58,78),(149,73),(273,65),(-235,73)],
    690: [(51,73),(143,55),(144,74),(-224,67)],
    735: [(50,75),(151,64),(-180,66)],
    780: [(52,74),(117,50),(148,69),(-182,65)],
    825: [(47,77),(146,68),(-228,71)],
    870: [(39,72),(150,68),(-231,70)],
    960: [(39,68),(154,65),(-214,68)],
    1050: [(37,69),(155,64),(-210,70)],
    1140: [(38,69),(155,64),(-206,69)],
    1230: [(46,57),(142,59),(-201,66)],
}
# Handheld calibration frames, half resolution crop starting at row 120.
HAND = {0:[(94,66)],3:[(89,72)],6:[(78,76),(102,65)],9:[(79,70),(110,59)],
        12:[(84,62),(144,53)],15:[(87,63),(273,62)],18:[(85,67),(181,64)],
        21:[(84,70),(181,64)],24:[(86,68),(181,59)],27:[(94,56)],30:[(85,60),(253,61),(-201,55)]}


def network():
    layers = []
    channels = 3
    for width, stride in [(16,2),(24,2),(32,1),(48,2),(64,1),(64,1),(48,1)]:
        layers.extend([nn.Conv2d(channels,width,3,stride,1,bias=False),
                       nn.BatchNorm2d(width),nn.SiLU()])
        channels = width
    return nn.Sequential(*layers,nn.Conv2d(channels,2,1))


def examples():
    cap = cv2.VideoCapture(str(DATA/'aquarium-90s.mp4'))
    for i in range(max(CLIP)+1):
        ok, frame = cap.read()
        if i in CLIP:
            yield frame, [(50+abs(x)/.65,180+y/.65,int(x<0)) for x,y in CLIP[i]]
    cap.release()
    for i,points in HAND.items():
        yield cv2.imread(str(DATA/f'checkhand{i}.jpg')), [(2*abs(x),120+2*y,int(x<0)) for x,y in points]
    # Include orange tails behind grey fish as hard negatives.
    extra = {
        'later0': [(329,264),(236,286),(-459,272)],
        'later60': [(319,243),(435,272)],
        'later100': [(192,274),(411,269)],
        'fresh': [(195,344),(558,349)],
        'blue0': [(198,344),(584,350)],
        'blue8': [(196,344),(583,350)],
        'blue14': [(196,344),(583,350)],
        'wire0': [(225,285),(543,286),(-184,260)],
        'wire4': [(187,286),(507,286),(-142,262)],
        'wire8': [(191,285),(500,286),(-150,264)],
        'wire12': [(177,271),(487,276),(-139,251)],
        'angle': [(237,250),(531,275)],
        'dim0': [(109,305),(428,320)],
        'dim2': [(109,305),(428,320)],
        'dim4': [(109,305),(428,320)],
        'dim8': [(109,305),(428,320)],
        'dim10': [(109,305),(428,320)],
        'gold0': [(182,330),(-445,311)],
        'gold4': [(179,328),(-444,310)],
        'gold8': [(182,329),(-444,310)],
        'late': [(106,343),(-199,328)],
        'amber0': [(161,324),(369,309)],
        'amber8': [(164,326),(397,302)],
        'more0': [(207,269),(310,220)],
        'more4': [(211,264)],
        'more8': [(215,255)],
        'more12': [(213,273),(462,271)],
        'more20': [(215,259),(545,260)],
        'more24': [(210,269),(528,277)],
    }
    for name, points in extra.items():
        yield cv2.imread(str(DATA/f'check{name}.jpg')), [(abs(x),y,int(x<0)) for x,y in points]
    for i in [25,220]:
        yield cv2.imread(str(DATA/f'check{i}.jpg')), []


def train():
    torch.manual_seed(42)
    torch.set_num_threads(2)
    torch.backends.cudnn.allow_tf32 = True
    images, labels = [], []
    y,x = np.mgrid[:30,:40]
    for frame,points in examples():
        images.append(cv2.resize(frame,(320,240)))
        heat = np.zeros((2,30,40), np.float32)
        for u,v,k in points:
            heat[k] = np.maximum(heat[k],np.exp(-((x-u/16)**2+(y-v/16)**2)/2.2))
        labels.append(heat)
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    data = torch.tensor(np.stack(images),device=device).permute(0,3,1,2).float()/127.5-1
    target = torch.tensor(np.stack(labels),device=device)
    model = network().to(device,memory_format=torch.channels_last)
    opt = torch.optim.AdamW(model.parameters(),lr=.003)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt,600)
    for step in range(600):
        idx = torch.randint(len(images),(8,),device=device)
        a = torch.eye(2,3,device=device).repeat(8,1,1)
        a[:,0,0] = torch.rand(8,device=device)*.48+.76
        a[:,1,1] = a[:,0,0]
        a[:,0,0] *= torch.randint(2,(8,),device=device)*2-1
        a[:,0,1] = torch.randn(8,device=device)*.07
        a[:,1,0] = -a[:,0,1]*a[:,0,0].sign()
        a[:,:,2] = torch.randn(8,2,device=device)*.11
        def warp(batch):
            return F.grid_sample(batch,F.affine_grid(a,batch.shape,align_corners=False),align_corners=False)
        im = warp(data[idx])
        exposure = .55 + .65*torch.rand(8,1,1,1,device=device)
        im = (im+1)*exposure-1
        im = im*(.75+torch.rand(8,1,1,1,device=device)*.5)+.12*torch.randn(8,3,1,1,device=device)
        truth = warp(target[idx])
        pred = model(im.contiguous(memory_format=torch.channels_last)).sigmoid()
        loss = ((pred-truth).square()*(1+8*truth)).mean()
        opt.zero_grad()
        loss.backward()
        opt.step()
        sched.step()
        if (step+1)%100==0:
            print(step+1,loss.item(),flush=True)
            MODEL.parent.mkdir(exist_ok=True)
            save_file({k:v.cpu().contiguous() for k,v in model.state_dict().items()},str(MODEL))


if __name__ == '__main__':
    train()
