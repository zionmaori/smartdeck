// Run deckgen.py build first. Compile with C++17 and include .cache and the repo root.
#include "deck_buddy.h"
#include <cassert>
#include <cstdio>
#include <vector>
#include <string>
#include <fstream>

template<class T> struct Guarded {
  std::vector<T> data;
  Guarded(int n) : data(n+128,T(0x35a5)) {}
  T *pixels(){return data.data()+64;}
  void check() const {
    for(int i=0;i<64;i++) assert(data[i]==T(0x35a5) && data[data.size()-1-i]==T(0x35a5));
  }
};

// Write a native frame for inspection, with just a dark UI surface under the dashboard.
template<class T> void dump(const std::string& name,T *p,int w,int h) {
  std::ofstream o(name,std::ios::binary);
  assert(o && !(w%4));
  auto le=[&](int n,int count=4){ for(int i=0;i<count;i++) o.put(char(n>>(8*i))); };
  o<<"BM"; le(54+w*h*3); le(0); le(54); le(40); le(w); le(h); le(1,2); le(24,2);
  le(0); le(w*h*3); le(0);le(0);le(0);le(0);
  for(int y=h-1;y>=0;--y) for(int x=0;x<w;++x) {
    uint32_t v=p[y*w+x];
    if constexpr(sizeof(T)==2) {
      o.put(char((v&31)*255/31)); o.put(char(((v>>5)&63)*255/63)); o.put(char((v>>11)*255/31));
    } else for(int c=0;c<3;++c) {
      unsigned a=v>>24;
      o.put(char((((v>>(8*c))&255)*a+19*(255-a))/255));
    }
  }
}

int main(int argc,char **argv) {
  const std::string out=argc>1?argv[1]:"";
  assert(hz_activity(2,false)==HZ_HEARING && hz_activity(1,false)==HZ_THINKING);
  assert(hz_activity(3,false)==HZ_THINKING && hz_activity(4,true)==HZ_SPEAKING);
  assert(hz_activity(0,false)==HZ_READY && hz_activity(2,true)==HZ_HEARING);
  constexpr int N=HzArt::N;
  Guarded<uint16_t> full(N*N),surface(N*N);
  Guarded<uint32_t> thumb(HzPeek::W*HzPeek::H);
  HzArt art;
  static HzPeek peek;
  art.px=full.pixels();art.bg=surface.pixels();
  const char *names[]={"idle","listening","thinking","speaking"};
  for(int theme=0;theme<2;++theme) {
    uint32_t color=theme ? 0xff7d32 : 0x46ffe3;
    for(int i=0;i<4;i++) {
      art.turn(0);
      art.phase=0;peek.phase=0;
      art.draw(0,.2f,0,HzActivity(i),false,color);
      peek.draw(thumb.pixels(),0,.2f,0,false,false,color,HzActivity(i));
      if (!out.empty()) {
        std::string stem=out+(theme ? "ember-" : "mint-")+names[i];
        dump(stem+".bmp",art.px,N,N);
        dump(stem+"-small.bmp",thumb.pixels(),256,208);
      }
      assert(art.px[0]==0 && art.px[288*N+288]!=0xffff);
      assert(thumb.pixels()[0]==0 && (thumb.pixels()[104*256+128]>>24)==255);
      std::vector<uint16_t> ref(art.px,art.px+N*N);
      for(int rot:{90,180,270}) {
        art.turn(rot);art.phase=0;
        art.draw(0,.2f,0,HzActivity(i),false,color);
        int bad=0;
        for(int y=0;y<N;++y) for(int x=0;x<N;++x) {
          int xx=rot==90?N-y:rot==270?y:N-x, yy=rot==90?x:rot==270?N-x:N-y;
          if(xx<N && yy<N && ref[y*N+x]!=art.px[yy*N+xx])++bad;
        }
        assert(bad<N*N/100);
        full.check();surface.check();thumb.check();
      }
    }
  }
  for(int i=0;i<160;++i) {
    art.draw(i%HZ_MOODS,.04f,i%4,HzActivity((i/4)%4),true,0);
    peek.draw(thumb.pixels(),i%HZ_MOODS,.1f,float(i%3-1),i%7==0,true,0,HzActivity((i/2)%4));
    full.check();surface.check();thumb.check();
  }
  std::puts("Ceramic checks passed: four activity states, both sizes, four rotations, mood and buffer checks.");
}
