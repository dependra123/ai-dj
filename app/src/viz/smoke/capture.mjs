import process from 'node:process'
// Run from repo root. shot.mjs evaluates after capturing, so each shot arms the next.
import { execFileSync } from 'node:child_process'
const root = 'app/src/viz/smoke/captures/' + Date.now()
const toggle = "window.dispatchEvent(new KeyboardEvent('keydown',{code:'KeyV'}))"
function shot(folder, expression, at = 1) {
  execFileSync(
    process.execPath,
    [
      'scripts/shot.mjs',
      '--size',
      '1920x1080',
      '--out',
      root + '/' + folder,
      '--at',
      String(at),
      '--eval',
      expression
    ],
    { stdio: 'inherit' }
  )
}
if (process.argv.includes('--fps')) {
  shot(
    'performance',
    `(async()=>{
 const s=window.__smoke
 if(!s)throw Error('Select smoke first')
 s.capture('')
 const canvas=s.fluid.renderer.domElement
 if(canvas.width!==1920||canvas.height!==1080)throw Error('Expected 1920x1080 smoke canvas')
 const previous=s.previewDemoLyrics,results=[]
 try{
 for(const preview of [false,true]){
 s.previewDemoLyrics=preview
 const times=new Float32Array(300000)
 const start=s.frames,commits=s.commits,t=performance.now()
 let last=t,n=0
 await new Promise(done=>{function tick(now){
 times[n++]=now-last;last=now
 if(now-t>=300000)done();else requestAnimationFrame(tick)
 }requestAnimationFrame(tick)})
 if(window.__smoke!==s)throw Error('Stage changed')
 const frames=s.frames-start
 results.push({preview,frames,fps:frames*1000/(last-t),p95:times.subarray(0,n).sort()[Math.floor(n*.95)],commits:s.commits-commits})
 }
 }finally{s.previewDemoLyrics=previous}
 return results
 })()`,
    5
  )
} else {
  const scenes = [
    'material-0-no-lyrics',
    'material-0-hook',
    'material-0.5-no-lyrics',
    'material-0.5-hook',
    'material-1-no-lyrics',
    'material-1-hook',
    'partial',
    'verse',
    'stack',
    'hero',
    'long',
    'reverse',
    'switch',
    'filter_fade',
    'drop_on_1',
    'tempo_jump',
    'vinyl_brake',
    'transition_backspin',
    'beat',
    'blend',
    'hard_cut',
    'hook',
    'backspin',
    'brake',
    'stutter',
    'echo',
    'acapella_over_beat',
    'double_drop',
    'ai_bridge',
    'tag',
    'riser',
    'impact',
    'go_crazy',
    'filter',
    'drop',
    'bass_swap',
    'no-lyrics'
  ]
  shot('warmup', `if(window.__smoke){${toggle}}`, 4)
  shot('orb', `if(!window.__viz)throw Error('Missing orb');${toggle}`, 2)
  let previous = 'smoke'
  for (const name of [...scenes, '']) {
    const material = /^material-(0|0\.5|1)-(.+)$/.exec(name)
    shot(
      previous,
      `if(!window.__smoke||__smoke.client.store.getState().hello?.engine_version!=='mock')throw Error('Need mock smoke');__smoke.materialMix=${material?.[1] ?? 0};__smoke.capture(${JSON.stringify(material?.[2] ?? name)})`,
      previous === 'smoke' ? 4 : 1
    )
    previous = name
  }
}
