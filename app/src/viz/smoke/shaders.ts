import { config as c } from './config'
export const vertexShader = 'varying vec2 v; void main(){v=uv;gl_Position=vec4(position.xy,0.,1.);}'
export const header = `
varying vec2 v;
uniform sampler2D velocity,pressure,divs,dye,mask,blurMap,ink;
uniform vec4 centers;
uniform float materialMix;
uniform float sweep,reverseSweep,kick,burst,bass,accentAge,centerRing,wakeAge;
uniform vec2 grid,texel,gains;
uniform float aspect,dt,t,spin,pull,hit,word,energy,split,retain,ring,echo,tag,veil,bridge;
uniform float white,offset,impact,rim,light,flash,mark,lyrics,trail;
uniform vec3 coreA,coreB,edgeA,edgeB,glowA,glowB,accentA,accentB;
#define X vec2(grid.x,0.)
#define Y vec2(0.,grid.y)
#define inkAspect (texel.y/texel.x)
vec2 fitted(vec2 q){return (q-.5)*vec2(aspect,1.)*max(1.,inkAspect/aspect);}
#define p fitted(v)
#define radius length(p)
#define dir (p/max(.008,radius))
vec2 readV(vec2 q){return texture2D(velocity,q).xy;}
float scalar(sampler2D s,vec2 q){return texture2D(s,q).x;}
vec4 packV(vec2 a){return vec4(a,0.,1.);}
vec4 packS(float a){return vec4(a,0.,0.,1.);}
float wall(vec2 q){vec3 m=texture2D(mask,q).rgb;return max(m.r,m.g*max(0.,m.b-wakeAge));}
float slope(vec2 q){return texture2D(blurMap,q).a;}
float band(float d,float width){return 1.-smoothstep(0.,width,abs(d));}
float wave(float age){return band(radius-age*.94,.035)*max(0.,1.-age);}
float fronts(){return wave(ring)+.65*wave(echo)+.4*wave(echo-.24)+.2*wave(echo-.48);}
vec2 source(float side){
 return p-(side<0.?centers.xy:centers.zw);}
float jet(vec2 q){return exp(-dot(q,q)*64.);}
float density(vec2 q){return dot(texture2D(dye,q).rg,vec2(1.));}
float denseWeight(float d){return smoothstep(${c.denseStart},${c.denseStart + 0.25},d);}
float sparkle(vec3 cell){
 vec3 h=fract(cell*vec3(.1031,.1030,.0973));
 h+=dot(h,h.yzx+33.33);
 return fract((h.x+h.y)*h.z);
}
float hash(vec2 q){return fract(52.982*fract(dot(q,vec2(.06711,.005837))));}
void main(){
`
export const passes = {
  advect: `gl_FragColor=packV(readV(v-grid*dt*readV(v))*pow(retain,dt));`,
  curl: `float w=.5*(readV(v+X).y-readV(v-X).y-readV(v+Y).x+readV(v-Y).x);gl_FragColor=packS(mix(w,clamp(w,-${c.maxCurl},${c.maxCurl}),denseWeight(density(v))));`,
  force: `
 vec2 grad=vec2(abs(scalar(divs,v+X))-abs(scalar(divs,v-X)),abs(scalar(divs,v+Y))-abs(scalar(divs,v-Y)));
 vec2 a=vec2(grad.y,-grad.x)/max(.001,length(grad))*scalar(divs,v)*${c.curl};
 a+=-p*pull+vec2(-p.y,p.x)*spin;
 for(int i=0;i<2;i++){
 float s=float(i)*2.-1.;
 vec2 q=source(s);
 float weight=jet(q);
 a+=weight*(vec2(s,.45)*max(0.,kick*s)+(1.-step(.001,lyrics))*q*12.*(burst+bass*hit));
 a+=weight*(vec2(-s*.19,.12*sin(t*2.+s))+vec2(-q.y,q.x)*(2.+split*5.)*s)*(1.+energy);
 }
 a+=dir*(hit*${c.beatPush}*exp(-5.*radius)+fronts()*.36);
 a+=word*${c.wordPush}*vec2(slope(v-X)-slope(v+X),slope(v-Y)-slope(v+Y));
 vec2 speed=readV(v)+dt*a;
 speed*=1.-smoothstep(.46,.5,abs(v-.5));
 gl_FragColor=packV(clamp(speed,vec2(-5.),vec2(5.))*(1.-wall(v)));`,
  divergence: `gl_FragColor=packS(.5*(readV(v+X).x-readV(v-X).x+readV(v+Y).y-readV(v-Y).y));`,
  solve: `gl_FragColor=packS(.25*(scalar(pressure,v-X)+scalar(pressure,v+X)+scalar(pressure,v-Y)+scalar(pressure,v+Y)-scalar(divs,v)));`,
  project: `vec2 g=vec2(scalar(pressure,v+X)-scalar(pressure,v-X),scalar(pressure,v+Y)-scalar(pressure,v-Y));
 vec2 speed=(readV(v)-.5*g)*(1.-wall(v));
 speed*=mix(1.,${c.maxSpeed.toFixed(3)}/max(${c.maxSpeed.toFixed(3)},length(speed)),denseWeight(density(v)));
 gl_FragColor=packV(speed);`,
  paint: `
 vec2 q=v-grid*dt*(readV(v)+dir*hit*1.4*exp(-3.*radius));
 vec2 old=mix(texture2D(dye,q).rg,texture2D(dye,v).rg,trail);
 vec2 feed=vec2(jet(source(-1.)),jet(source(1.)))*gains;
 float fine=.58+.42*sin(140.*p.y+6.*sin(19.*p.x+t)+3.*sin(39.*p.y-t)+t*3.);
 vec2 base=old*pow(retain,dt);
 vec2 d=base+dt*(1.-smoothstep(vec2(.65),vec2(1.),base))*(feed*(.085+.07*energy)*fine+vec2(.004)*exp(-5.*radius)+.08*fronts()*gains);
 gl_FragColor=vec4(min(d,vec2(1.)),0.,1.);`,
  display: `
 float noise=hash(gl_FragCoord.xy+floor(t*27.));
 vec2 q=v;
 float fleck=0.;
 if(bridge>0.){
 vec3 cell=vec3(floor(gl_FragCoord.xy*.5),floor(t*27.));
 fleck=sparkle(cell);
 q+=bridge*.16*(vec2(sparkle(cell.yzx),sparkle(cell.zxy))-.5);
 }
 vec2 d=texture2D(dye,q).rg;
 float sum=d.x+d.y,k=mix(v.x,1.-v.x,reverseSweep);
 float width=${c.sweepWidth};
 k=smoothstep(k-width,k+width,mix(-width,1.+width,sweep));
 float body=(1.-exp(-2.*sum))*veil;
 vec2 x=vec2(texel.x,0.)*2.,y=vec2(0.,texel.y)*2.;
 vec2 gradient=vec2(density(q+x)-density(q-x),density(q+y)-density(q-y));
 float edge=length(gradient);
 float shear=length(readV(v+X)-readV(v-Y));
 float peak=smoothstep(${c.bloomThreshold},1.3,shear+hit);
 float bloom=0.;
 if(peak>0.){
 float soft=.25*(density(q+x*6.)+density(q-x*6.)+density(q+y*6.)+density(q-y*6.));
 bloom=peak*min(1.,soft);
 }
 vec3 accent=mix(accentA,accentB,k);
 vec3 core=mix(coreA,coreB,k);
 vec3 smoke=core*sqrt(sum/(sum+.55)*veil)+accent*body*smoothstep(.25,1.5,shear)*${c.accentGain}
 +mix(edgeA,edgeB,k)*min(.8,edge)*rim*${c.edgeGain}
 +mix(glowA,glowB,k)*bloom*${c.bloom};
 if(materialMix>0.){
 // Both dye channels share the same linear core luminance. Normalize height by coreY.
 float relief=8.+4.*bass+6.*hit;
 vec3 n=normalize(vec3(-gradient*relief,1.));
 float spec=pow(max(0.,dot(n,normalize(vec3(-.42,.54,1.)))),96.);
 float strip=pow(max(0.,dot(n,normalize(vec3(.8,-.25,1.)))),24.);
 float fresnel=1.-n.z;
 vec3 metal=body*(.055*core+(.42+.55*accent)*spec+.48*core*strip
 +mix(edgeA,edgeB,k)*rim*fresnel*fresnel);
 smoke=mix(smoke,metal,materialMix);
 }
 if(offset>0.)smoke.rb+=.45*vec2(density(q+vec2(offset,0.))-sum,density(q-vec2(offset,0.))-sum);
 smoke*=1.-impact*(1.-smoothstep(.16,.22,radius));
 smoke*=1.-.92*band(radius-tag,.012);
 smoke+=accent*(fronts()*.45+hit*.32*band(radius-.46*(1.-hit),.022));
 smoke+=vec3(white*band(radius-.2,.018));
 smoke*=mix(1.,step(.78,fleck)*2.,bridge)*light*(1.-smoothstep(.48,${c.vignetteEnd},radius));
 float dust=step(.998,hash(floor(v*vec2(960.,540.)+vec2(t*2.,-t*4.))));
 vec3 col=vec3(5.,5.,7.)/255.+smoke+dust*${c.dust}+(noise-.5)*${c.grain};
 if(lyrics>0.){
 vec3 glyph=texture2D(ink,v).rgb;
 col+=lyrics*glyph.b*${c.ghost}*(1.-body);
 vec2 m=(v-vec2(${c.markX},1.-${c.markY}))*vec2(aspect,1.);
 float w=${c.markPx.toFixed(3)}/1080.;
 vec2 oval=mat2(.9,.435,-.435,.9)*m;
 float stroke=mark<1.?band(m.y,w)*step(abs(m.x),.087):
 mark<2.?band(length(oval*vec2(.55,1.))-.043,w):
 band((abs(m.x)-abs(m.y))*.707,w)*step(abs(m.x),.053);
 col+=accent*lyrics*(stroke*(1.-accentAge)+centerRing*${c.ringGain}*wave(accentAge));
 col*=1.-glyph.g*lyrics*${c.shadowAlpha};
 col=mix(col,vec3(1.),glyph.r*lyrics);
 }
 gl_FragColor=vec4(mix(col,1.-col,flash),1.);`
}
