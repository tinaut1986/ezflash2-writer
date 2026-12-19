import gzip, json, sys
def fmt(usb):
    out=[];prev=None;n=0
    for d,p,h in usb:
        b=bytes.fromhex(h)
        if d=='w' and p==3 and b[0]==0x19: s='W%X=%X'%(b[1]|b[2]<<8|b[3]<<16,b[4]|b[5]<<8)
        elif d=='w' and p==3 and b[0]==0x1A: s='R%X'%(b[1]|b[2]<<8|b[3]<<16)
        elif d=='r' and p==10: continue
        elif d=='w' and p==1: s='DATA%d'%len(b)
        else: s='%s%d:%s'%(d,p,h[:24])
        if s==prev: n+=1; continue
        if prev: out.append(prev+('x%d'%(n+1) if n else ''))
        prev=s;n=0
    if prev: out.append(prev+('x%d'%(n+1) if n else ''))
    return ' '.join(out)
g=json.load(gzip.open(sys.argv[1]))
for fam in sys.argv[2:]:
    for o in g[fam]['ops']:
        print(fam, o['op'], 'ret', hex(o['ret'] or 0), ':', fmt(o['usb'])[:int(sys.argv[0] and 700)])
