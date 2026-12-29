// Hezi in Ceramic. The large view goes straight to the rotated RGB565 display.
// The dashboard uses the same geometry with a transparent LVGL canvas.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include "ceramic_shell.h"

enum HzMood { HZ_CALM, HZ_HOT, HZ_IV, HZ_SLEEP, HZ_HAPPY, HZ_MUSIC, HZ_TIRED,
              HZ_WORRY, HZ_MORNING, HZ_ALERT, HZ_LISTEN, HZ_MOODS };

enum HzActivity { HZ_READY, HZ_HEARING, HZ_THINKING, HZ_SPEAKING };

static inline HzActivity hz_activity(int tk, bool speaking) {
  if (tk == 2) return HZ_HEARING;
  if (speaking) return HZ_SPEAKING;
  return (tk == 1 || tk == 3) ? HZ_THINKING : HZ_READY;
}

static inline uint32_t hz_light(int m, uint32_t theme) {
  if (m == HZ_WORRY || m == HZ_ALERT) return 0xff575d;
  if (m == HZ_HOT) return 0xff9b41;
  if (m == HZ_IV) return 0x74caff;
  if (m == HZ_SLEEP) return 0x979fed;
  if (m == HZ_TIRED) return 0xd9a665;
  return theme ? theme : 0x7affcd;
}

// Map material coordinates to the actual pixel buffer once per pose.
// Only the face and LEDs are drawn afresh on a steady frame.
template<class Pixel, int W, int H> struct Ceramic {
  static constexpr bool SMALL = sizeof(Pixel) == 4;
  static constexpr float SCALE = SMALL ? .455f : 1.f;
  Pixel *canvas = nullptr;
  int deg = 0, cached = -1;
  float phase = 0, cs = 1, sn = 0;
  uint32_t color = 0, soft = 0;
  int ox = W/2, oy = H/2;

  static inline uint16_t rgb565(uint32_t v) {
    return uint16_t(((v >> 8) & 0xf800) | ((v >> 5) & 0x07e0) | ((v >> 3) & 0x1f));
  }
  void turn(int d) { deg = d; cached = -1; }
  void basis(float tilt) {
    cs = cosf(tilt);
    sn = sinf(tilt);
    if (deg == 90) { std::swap(cs,sn); cs = -cs; }
    if (deg == 180) { cs = -cs; sn = -sn; }
    if (deg == 270) { std::swap(cs,sn); sn = -sn; }
  }
  // Sampling is sequential in destination order even on rotated glass.
  void housing(Pixel *dst, int pose) {
    if (cached == pose) return;
    cached = pose;
    basis(.055f * pose);
    const int dx = int(cs * 65536 / SCALE), dy = int(sn * 65536 / SCALE);
    for (int y=0; y<H; ++y) {
      int u = (210<<16) - (W/2)*dx + (y-H/2)*dy;
      int v = (175<<16) + (W/2)*dy + (y-H/2)*dx;
      for (int x=0; x<W; ++x, u+=dx, v-=dy) {
        unsigned ix = unsigned(u)>>16, iy = unsigned(v)>>16;
        uint32_t c = ix<420 && iy<350 ? ceramic_colors[ceramic_shell[iy*420+ix]] : 0;
        if constexpr (SMALL) *dst++ = c;
        else *dst++ = rgb565(c);
      }
    }
  }
  void position(Pixel *dst, const Pixel *bg, int drift) {
    canvas = dst;
    ox=W/2; oy=H/2;
    if (deg==90) ox-=drift;
    else if (deg==270) ox+=drift;
    else oy+=deg==180 ? -drift : drift;
    // Outer frame pixels are transparent/black so shifting by a few
    // columns is safe, including at the ends of rows.
    int shift = ox-W/2 + W*(oy-H/2);
    int count = W*H-std::abs(shift);
    memcpy(dst+std::max(0,shift), bg+std::max(0,-shift), count*sizeof(Pixel));
    if (shift>0) memset(dst,0,shift*sizeof(Pixel));
    if (shift<0) memset(dst+count,0,-shift*sizeof(Pixel));
  }
  void light(uint32_t rgb) {
    soft = rgb;
    color = ((rgb & 0xfefefeu)>>1) + 0x7f7f7fu;
  }
  // Emission is max-composited so overlapping stroke caps don't leave beads.
  inline void emit(int x, int y, uint32_t rgb, unsigned k) {
    if (k==0) return;
    auto &p=canvas[y*W+x];
    unsigned r=(((rgb>>16)&255)*k)>>8, g=(((rgb>>8)&255)*k)>>8, b=((rgb&255)*k)>>8;
    if constexpr (SMALL) {
      unsigned a=p>>24;
      if (a<255) {
        // Glow outside the silhouette uses unassociated alpha.
        if (a<k) p=(std::min(k,255u)<<24)|rgb;
      } else {
        p=0xff000000u | (std::max<unsigned>((p>>16)&255u,r)<<16)
                      | (std::max<unsigned>((p>>8)&255u,g)<<8) | std::max<unsigned>(p&255u,b);
      }
    } else {
      p=uint16_t((std::max<unsigned>(p>>11,r>>3)<<11) |
                 (std::max<unsigned>((p>>5)&63,g>>2)<<5) | std::max<unsigned>(p&31,b>>3));
    }
  }
  void line(float x0,float y0,float x1,float y1,float radius,float glow,float level=1.f) {
    float a=ox+(x0*cs-y0*sn)*SCALE, b=oy+(x0*sn+y0*cs)*SCALE;
    float c=ox+(x1*cs-y1*sn)*SCALE, d=oy+(x1*sn+y1*cs)*SCALE;
    float dx=c-a,dy=d-b,len=dx*dx+dy*dy, inv=len>.001f ? 1.f/len : 0;
    radius*=SCALE; glow*=SCALE;
    float reach=radius+glow+1, falloff=1.f/std::max(1.f,glow);
    int x0i=std::max(0,int(std::min(a,c)-reach)), x1i=std::min(W-1,int(std::max(a,c)+reach));
    int y0i=std::max(0,int(std::min(b,d)-reach)), y1i=std::min(H-1,int(std::max(b,d)+reach));
    for (int y=y0i; y<=y1i; ++y) {
      for (int x=x0i; x<=x1i; ++x) {
        float s=std::max(0.f,std::min(1.f,((x-a)*dx+(y-b)*dy)*inv));
        float px=x-a-s*dx, py=y-b-s*dy;
        float dist=sqrtf(px*px+py*py)-radius;
        if (dist>=glow+0.5f) continue;
        float strength=std::min(1.f,.5f-dist);
        float halo=std::max(0.f,1.f-std::max(0.f,dist)*falloff);
        float k=std::max(strength,.37f*halo*halo*halo);
        emit(x,y,strength>.45f ? color : soft,unsigned(level*256*k));
      }
    }
  }
  void lid(float cx,float y,float size,float arch) {
    for (int i=-5;i<5;++i) {
      float x0=i*.2f,x1=(i+1)*.2f;
      line(cx+size*x0,y+arch*x0*x0,cx+size*x1,y+arch*x1*x1,8.5f-3.f*x0*x0,12);
    }
  }
  void waves() {
    for (int side : {-1,1}) {
      for (int i=0;i<3;i++) {
        float r=15.f+15.f*i, level=.62f+.38f*sinf(phase*4-i*1.6f);
        for (int k=-4;k<4;++k) {
          float a=k*.20f, b=a+.20f;
          line(side*(213+r*cosf(a)), 8+r*sinf(a), side*(213+r*cosf(b)),8+r*sinf(b),2.6f,6,level);
        }
      }
    }
  }
  void meter() {
    for (int i=-4;i<=4;++i) {
      float amp=(.63f+.37f*sinf(phase*13+i*1.6f))*(.84f+.16f*cosf(phase*20+i));
      float h=6+(52-10*std::abs(i))*amp;
      float x=i*18.f;
      line(x,84,x,84-h,4,11);
    }
  }
  void draw_frame(Pixel *dst,Pixel *bg,int m,float dt,int face,HzActivity action,
                  bool dance,uint32_t accent,float gaze=0) {
    phase=fmodf(phase+std::min(dt,.3f),314.15927f);
    bool hear=action==HZ_HEARING, think=action==HZ_THINKING, talk=action==HZ_SPEAKING;
    bool sleep=m==HZ_SLEEP && action==HZ_READY;
    bool warning=(m==HZ_ALERT||m==HZ_WORRY) && !talk;
    int pose = think ? 4 : 0;
    housing(bg,pose);
    float drift=dance && action==HZ_READY ? -8.f*fabsf(sinf(phase*4)) : (sleep?1.8f:3.f)*sinf(phase*1.7f);
    position(dst,bg,int(drift*SCALE));
    light(hz_light(m,accent));
    float pulse=.82f+.18f*sinf(phase*2);
    for(int side : {-1,1}) {
      float x=side*189.f;
      line(x,-8,x,28,3.2f,12,sleep?.36f:pulse);
    }
    for (int j=-2;j<=2;++j) {
      float x=14.f*j, k=.64f+.36f*sinf(phase*(talk?10:3)-j*.6f);
      line(x+1,143,x-1,151,2.3f,6,sleep?.3f:k);
    }
    if (hear) waves();
    if (think) {
      for (int j=0;j<3;++j) {
        float x=31.f+j*25.f, y=-201.f-j*20.f+3*sinf(phase*3-j);
        line(x,y,x,y,5.f+j*2.f,12,.65f+.35f*cosf(phase*4-j*1.8f));
      }
    }
    bool grin=talk || (action==HZ_READY && (face==3||m==HZ_HAPPY||m==HZ_MORNING||m==HZ_MUSIC));
    for (int side : {-1,1}) {
      float x=side*(grin?70.f:58.f)+gaze*9+(think?17.f:0);
      float y=think?-16.f:3.f;
      if (sleep || face==1 || (face==2 && side>0 && !talk)) {
        line(x-18,y,x+18,y,4.f,8,sleep?.55f:1.f);
      } else if (warning) {
        line(x-side*21,y+4,x+side*21,y-14,8,13);
      } else if (grin) {
        lid(x,-20,32,25);
      } else {
        float h=think?(side>0 ? 11.f:22.f):m==HZ_TIRED?6.f:hear?30.f:24.f;
        line(x,y-h,x,y+h,18.5f,34);
      }
    }
    if (talk || (action==HZ_READY && m==HZ_MUSIC)) meter();
  }
};

struct HzArt : Ceramic<uint16_t,576,576> {
  static constexpr int N=576;
  uint16_t *px=nullptr, *bg=nullptr;
  void draw(int m,float dt,int face,HzActivity action,bool dance,uint32_t theme) {
    if (px && bg) draw_frame(px,bg,m,dt,face,action,dance,theme);
  }
};

struct HzPeek : Ceramic<uint32_t,256,208> {
  static constexpr int W=256,H=208;
  uint32_t background[W*H];
  void draw(uint32_t *out,int m,float dt,float look,bool blink,bool dance,uint32_t theme,HzActivity action) {
    draw_frame(out,background,m,dt,blink?1:0,action,dance,theme,look);
  }
};
