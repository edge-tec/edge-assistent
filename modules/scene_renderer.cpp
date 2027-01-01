// Small offline renderer for bounded, declarative scene plans. No script evaluation.
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <iostream>
#include <thread>
#include <vector>
using namespace std;
struct V {
    double x,y,z;
    V operator+(V b)const{return {x+b.x,y+b.y,z+b.z};}
    V operator-(V b)const{return {x-b.x,y-b.y,z-b.z};}
    V operator*(double k)const{return {x*k,y*k,z*k};}
};
double dot(V a,V b){return a.x*b.x+a.y*b.y+a.z*b.z;}
V unit(V a){return a*(1/sqrt(max(1.e-18,dot(a,a))));}
V cross(V a,V b){return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x};}
struct Part {int type; V pos,size,color,move; double metal;};
const V sun=unit({-0.6,1,0.45});
double hit(const Part &s,V o,V d,V &n){
    V p=o-s.pos;
    if(s.type==1){
        double b=dot(p,d),delta=b*b-dot(p,p)+s.size.x*s.size.x;
        if(delta<0)return -1;
        double t=-b-sqrt(delta);
        n=unit(p+d*t);return t;
    }
    if(s.type==2){
        double a=d.x*d.x+d.z*d.z,b=p.x*d.x+p.z*d.z;
        double delta=b*b-a*(p.x*p.x+p.z*p.z-s.size.x*s.size.x);
        if(delta<0)return -1;
        double t=(-b-sqrt(delta))/max(a,1.e-12);
        if(abs(p.y+t*d.y)<s.size.y){
            n=unit({p.x+t*d.x,0,p.z+t*d.z});return t;
        }
        if(abs(d.y)<1.e-10)return -1;
        t=((d.y>0?-1:1)*s.size.y-p.y)/d.y;
        V q=p+d*t;n={0,d.y>0?-1.:1.,0};
        return q.x*q.x+q.z*q.z<=s.size.x*s.size.x?t:-1;
    }
    double lo=-1.e10,hi=1.e10;
    auto slab=[&](double v,double w,double r,V normal){
        if(abs(w)<1.e-10)return abs(v)<=r;
        double a=(-v-r)/w,b=(-v+r)/w;
        if(a>b)swap(a,b);
        if(a>lo){lo=a;n=normal*(w>0?-1.:1.);}
        hi=min(b,hi);return lo<=hi && hi>0;
    };
    if(!slab(p.x,d.x,s.size.x,{1,0,0}) || !slab(p.y,d.y,s.size.y,{0,1,0})
       || !slab(p.z,d.z,s.size.z,{0,0,1}))return -1;
    return lo;
}
V trace(const vector<Part>&parts,V eye,V d){
    double best=1.e8; V n{},color{};double metal=0;
    if(d.y<0){best=-eye.y/d.y;n={0,1,0};color={.36,.43,.46};}
    for(auto &s:parts){
        V normal{}; double t=hit(s,eye,d,normal);
        if(t>.001 && t<best){best=t;n=normal;color=s.color;metal=s.metal;}
    }
    V sky=V{.87,.92,1.}-V{.65,.49,.22}*max(0.,d.y);
    if(best>300)return sky;
    V p=eye+d*best;
    double light=max(0.,dot(n,sun));
    if(light>0)for(auto &s:parts){
        V dummy{};if(hit(s,p+n*.002,sun,dummy)>0){light=0;break;}
    }
    double grain=sin(97*p.x+54*p.z)*sin(124*p.y+85*p.z)*.04;
    double spec=pow(max(0.,dot(n,unit(sun-d))),8+80*metal)*light;
    double rim=pow(1.-clamp(-dot(n,d),0.,1.),3);
    V lit=color*(.48+.1*n.y+.54*light+grain)+V{1,.95,.83}*(spec*(.2+metal))+sky*(rim*(.07+.28*metal));
    double fog=1-exp(-best*.012);
    return lit*(1-fog)+sky*fog;
}
int main(){
    int w,h,frames,count;double angle,travel,height,radius,target;
    if(!(cin>>w>>h>>frames>>count>>angle>>travel>>height>>radius>>target)
        ||w<1||h<1||w>1920||h>1920||count<1||count>64||frames<1||frames>18000)return 2;
    vector<Part> source(count);
    for(auto &s:source)if(!(cin>>s.type>>s.pos.x>>s.pos.y>>s.pos.z>>s.size.x>>s.size.y>>s.size.z
        >>s.color.x>>s.color.y>>s.color.z>>s.move.x>>s.move.y>>s.move.z>>s.metal))return 3;
    vector<unsigned char> pixels(w*h*3);
    int threads=clamp((int)thread::hardware_concurrency()-1,1,10);
    for(int f=0;f<frames;f++){
        double t=frames==1?.5:double(f)/(frames-1);
        double a=(angle+travel*(t-.5))*.01745329252;
        V eye={sin(a)*radius,height,cos(a)*radius};
        V forward=unit(V{0,target,0}-eye),right=unit(cross(forward,{0,1,0})),up=cross(right,forward);
        auto parts=source;
        for(auto &s:parts)s.pos=s.pos+s.move*(.5-.5*cos(t*3.14159265));
        vector<thread> pool;
        for(int id=0;id<threads;id++)pool.emplace_back([&,id]{
            double focal=min(w,h)*1.18;
            for(int y=id;y<h;y+=threads)for(int x=0;x<w;x++){
                V d=unit(forward*focal+right*(x+.5-w*.5)+up*(h*.5-y-.5));
                V c=trace(parts,eye,d);
                int off=3*(y*w+x);
                for(double k:{c.x,c.y,c.z})pixels[off++]=(unsigned char)(255*clamp(k,0.,1.));
            }
        });
        for(auto &worker:pool)worker.join();
        if(fwrite(pixels.data(),1,pixels.size(),stdout)!=pixels.size())return 4;
    }
}
