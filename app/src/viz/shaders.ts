export const RIPPLES = 8

/** 3D simplex noise by Ian McEwan (Ashima Arts) and Stefan Gustavson, MIT. github.com/stegu/webgl-noise */
const SIMPLEX = /* glsl */ `
vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec4 permute(vec4 x) { return mod289(((x * 34.0) + 10.0) * x); }
vec4 taylorInvSqrt(vec4 r) { return 1.79284291400159 - 0.85373472095314 * r; }
float snoise(vec3 v) {
  const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
  const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);
  vec3 i = floor(v + dot(v, C.yyy));
  vec3 x0 = v - i + dot(i, C.xxx);
  vec3 g = step(x0.yzx, x0.xyz);
  vec3 l = 1.0 - g;
  vec3 i1 = min(g.xyz, l.zxy);
  vec3 i2 = max(g.xyz, l.zxy);
  vec3 x1 = x0 - i1 + C.xxx;
  vec3 x2 = x0 - i2 + C.yyy;
  vec3 x3 = x0 - D.yyy;
  i = mod289(i);
  vec4 p = permute(permute(permute(
      i.z + vec4(0.0, i1.z, i2.z, 1.0))
    + i.y + vec4(0.0, i1.y, i2.y, 1.0))
    + i.x + vec4(0.0, i1.x, i2.x, 1.0));
  float n_ = 0.142857142857;
  vec3 ns = n_ * D.wyz - D.xzx;
  vec4 j = p - 49.0 * floor(p * ns.z * ns.z);
  vec4 x_ = floor(j * ns.z);
  vec4 y_ = floor(j - 7.0 * x_);
  vec4 x = x_ * ns.x + ns.yyyy;
  vec4 y = y_ * ns.x + ns.yyyy;
  vec4 h = 1.0 - abs(x) - abs(y);
  vec4 b0 = vec4(x.xy, y.xy);
  vec4 b1 = vec4(x.zw, y.zw);
  vec4 s0 = floor(b0) * 2.0 + 1.0;
  vec4 s1 = floor(b1) * 2.0 + 1.0;
  vec4 sh = -step(h, vec4(0.0));
  vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
  vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;
  vec3 p0 = vec3(a0.xy, h.x);
  vec3 p1 = vec3(a0.zw, h.y);
  vec3 p2 = vec3(a1.xy, h.z);
  vec3 p3 = vec3(a1.zw, h.w);
  vec4 norm = taylorInvSqrt(vec4(dot(p0, p0), dot(p1, p1), dot(p2, p2), dot(p3, p3)));
  p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
  vec4 m = max(0.5 - vec4(dot(x0, x0), dot(x1, x1), dot(x2, x2), dot(x3, x3)), 0.0);
  m = m * m;
  return 105.0 * dot(m * m, vec4(dot(p0, x0), dot(p1, x1), dot(p2, x2), dot(p3, x3)));
}`

export const ORB_VERTEX = /* glsl */ `
attribute vec3 bary;
uniform float uFreq, uAmp, uFine, uBass, uPunch, uSharp;
uniform vec3 uFlow;
uniform vec4 uRipple[${RIPPLES}];
uniform float uRippleAge[${RIPPLES}];
varying vec3 vBary;
varying vec3 vSphere;
varying float vFresnel;
varying float vCrest;
varying float vCell;
${SIMPLEX}

float ripples(vec3 p) {
  float sum = 0.0;
  float k = mix(9.0, 16.0, uSharp);
  float w = mix(11.0, 22.0, uSharp);
  for (int i = 0; i < ${RIPPLES}; i++) {
    float size = uRipple[i].w;
    if (size <= 0.0) continue;
    float age = uRippleAge[i];
    float dist = acos(clamp(dot(p, uRipple[i].xyz), -1.0, 1.0));
    // The wave spreads from its source, so nothing moves before the front reaches it.
    float front = smoothstep(0.0, 0.35, age * w / k + 0.1 - dist);
    sum += size * sin(k * dist - w * age) * exp(-age / 0.6) * front;
  }
  return sum;
}

float displace(vec3 p) {
  float n = snoise(p * uFreq + uFlow.x);
  n += 0.3 * snoise(p * uFreq * 1.9 - uFlow.y);
  n += 0.05 * uFine * snoise(p * uFreq * 3.7 + uFlow.z);
  return n * uAmp + uBass + ripples(p) + uPunch;
}

void main() {
  const float EPS = 0.012;
  vec3 p = position;
  vec3 t1 = normalize(cross(p, abs(p.y) < 0.9 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0)));
  vec3 t2 = cross(p, t1);
  vec3 p1 = normalize(p + t1 * EPS);
  vec3 p2 = normalize(p + t2 * EPS);
  float d = displace(p);
  vec3 pos = p * (1.0 + d);
  vec3 q1 = p1 * (1.0 + displace(p1));
  vec3 q2 = p2 * (1.0 + displace(p2));
  vec3 normal = normalize(normalMatrix * cross(q1 - pos, q2 - pos));
  vec4 view = modelViewMatrix * vec4(pos, 1.0);
  vFresnel = 1.0 - abs(dot(normal, normalize(view.xyz)));
  vCrest = clamp((d - uBass - uPunch) / max(uAmp, 0.001) * 0.5 + 0.5, 0.0, 1.0);
  vBary = bary;
  vSphere = p;
  vCell = fract(sin(float(gl_VertexID / 3) * 12.9898) * 43758.5453);
  gl_Position = projectionMatrix * view;
}`

const ORB_FRAGMENT_HEAD = /* glsl */ `
uniform vec3 uCore, uEdge, uGlow, uCore2, uEdge2, uWipeDir;
uniform float uWipe, uDissolve, uFlash, uGain;
varying vec3 vBary;
varying vec3 vSphere;
varying float vFresnel;
varying float vCrest;
varying float vCell;

/** Share of the second palette here: it creeps in from the uWipeDir side as uWipe goes 0 to 1. */
float wiped() { return smoothstep(-0.2, 0.2, dot(vSphere, uWipeDir) + mix(-1.3, 1.3, uWipe)); }
`

export const LINE_FRAGMENT = /* glsl */ `
uniform float uWidth, uHighSharp, uLineGain, uRimGain;
${ORB_FRAGMENT_HEAD}
void main() {
  if (vCell < uDissolve) discard;
  vec3 px = vBary / max(fwidth(vBary), 1e-6);
  // Each triangle draws its half of a shared edge.
  float soft = mix(0.8, 0.5, uHighSharp);
  vec3 cover = clamp((uWidth * 0.5 + soft * 0.5 - px) / soft, 0.0, 1.0);
  float line = max(cover.x, max(cover.y, cover.z));
  float rim = vFresnel * vFresnel;
  float side = wiped();
  vec3 color = mix(mix(uCore, uCore2, side), mix(uEdge, uEdge2, side), rim);
  color = mix(color, uGlow, 0.25 * (1.0 - rim));
  color = mix(color, vec3(1.0), uFlash);
  float bright = uLineGain * (0.15 + 0.45 * vCrest + uRimGain * rim * rim) * (1.0 + 2.0 * uFlash);
  gl_FragColor = vec4(color * line * bright * uGain, 1.0);
}`

export const FILL_FRAGMENT = /* glsl */ `
uniform float uFillAlpha;
${ORB_FRAGMENT_HEAD}
void main() {
  if (vCell < uDissolve) discard;
  vec3 color = mix(mix(uCore, uCore2, wiped()), vec3(1.0), uFlash);
  float cloud = 0.2 + 0.6 * vCrest + 2.0 * vFresnel * vFresnel;
  gl_FragColor = vec4(color * uFillAlpha * cloud * uGain, 1.0);
}`

export const BACKGROUND_VERTEX = /* glsl */ `
varying vec2 vUv;
void main() {
  vUv = position.xy * 0.5 + 0.5;
  gl_Position = vec4(position.xy, 1.0, 1.0);
}`

export const BACKGROUND_FRAGMENT = /* glsl */ `
uniform vec3 uBase, uShadow, uGlow;
uniform float uShadowMix, uFog, uLift, uAspect, uTime, uCover, uCoverT, uCenter;
uniform sampler2D uCoverA, uCoverB;
varying vec2 vUv;

vec2 coverUv() {
  vec2 p = vUv - 0.5;
  p *= uAspect > 1.0 ? vec2(1.0, 1.0 / uAspect) : vec2(uAspect, 1.0);
  p += 0.03 * vec2(sin(uTime * 0.05), cos(uTime * 0.037));
  return p * 0.9 + 0.5;
}

void main() {
  float r = length((vUv - vec2(0.5, uCenter)) * vec2(uAspect, 1.0));
  vec3 color = mix(uBase, uShadow, uShadowMix * smoothstep(1.1, 0.1, r)) * uLift;
  // The reference sits in lit fog that thins toward the corners.
  color += uGlow * uFog / (1.0 + 2.8 * r * r) * uLift;
  if (uCover > 0.0) {
    vec2 uv = coverUv();
    color += mix(texture2D(uCoverA, uv).rgb, texture2D(uCoverB, uv).rgb, uCoverT) * uCover;
  }
  // Grain sized to 8-bit steps, or the slow gradients band.
  float grain = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233)) + fract(uTime) * 43.0) * 43758.5453) - 0.5;
  color += grain * 0.012 * sqrt(color);
  gl_FragColor = vec4(color, 1.0);
}`

export const PARTICLE_VERTEX = /* glsl */ `
attribute vec4 seed;
uniform float uTime, uTwinkleTime, uBurst, uPopulation, uTwinkle, uPixels;
varying float vBright;

void main() {
  // Each point rides its own tilted orbit in the shell between radius 1.3 and 2.2.
  float tilt = acos(seed.x * 2.0 - 1.0);
  float node = seed.y * 6.2831853;
  float angle = seed.z * 6.2831853 + uTime * mix(0.25, 0.7, seed.w);
  float radius = mix(1.3, 2.2, seed.w) + 0.04 * sin(uTime * 0.7 + seed.y * 40.0);
  radius += uBurst * (0.25 + 0.75 * fract(seed.x * 57.0));
  vec3 p = vec3(cos(angle), sin(angle) * sin(tilt), sin(angle) * cos(tilt)) * radius;
  p.xz = mat2(cos(node), sin(node), -sin(node), cos(node)) * p.xz;
  vec4 view = modelViewMatrix * vec4(p, 1.0);
  gl_Position = projectionMatrix * view;
  float size = uPixels * mix(0.6, 1.6, fract(seed.z * 91.0)) / -view.z;
  gl_PointSize = max(size, 1.5);
  float spark = pow(0.5 + 0.5 * sin(uTwinkleTime * mix(3.0, 9.0, seed.y) + seed.x * 80.0), 6.0);
  float present = smoothstep(0.0, 0.08, uPopulation - fract(seed.y * 37.0 + seed.w * 11.0));
  vBright = present * (0.35 + uBurst + uTwinkle * spark) * min(1.0, size / 1.5);
}`

export const PARTICLE_FRAGMENT = /* glsl */ `
uniform vec3 uAccent;
uniform float uGain;
varying float vBright;
void main() {
  float r = length(gl_PointCoord - 0.5) * 2.0;
  gl_FragColor = vec4(uAccent * vBright * uGain * smoothstep(1.0, 0.0, r), 1.0);
}`
