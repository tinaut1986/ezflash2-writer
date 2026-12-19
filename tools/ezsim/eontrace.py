import sys; sys.path.insert(0,'.')
import ezsim, classrun
fam=dict(ezsim.FAMILIES[sys.argv[1]]); fam['chips']=int(sys.argv[2]); fam['page_words']=int(sys.argv[6]) if len(sys.argv)>6 else 0; fam.setdefault('unlock',(0x555,0x2AA))
f=open('trace.txt','w')
import chain
orig=chain.setup
def setup(exe,hexfile,fam,image,log,ctor=None):
    def lg(s):
        f.write(s+'\n'); f.flush()
    return orig(exe,hexfile,fam,image,lg,ctor)
classrun.setup=setup
classrun.run(fam,int(sys.argv[3],16),int(sys.argv[5],16),show=False,ctor=int(sys.argv[4],16))
