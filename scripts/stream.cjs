// 25 fps source and edit frame numbers, end-exclusive. One reusable canvas per decoder.
const {spawn}=require('node:child_process'),{once}=require('node:events')
const path=require('node:path'),fs=require('node:fs')
const home=process.env.REELS_HOME||'D:/ReelsBatch/studio'
const {createCanvas,ImageData}=require(path.join(home,'node_modules','@napi-rs','canvas'))
const W=1080,H=1920,bytes=W*H*4, threads=process.env.REELS_THREADS||'2'
const center='scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920'
function launch(exe,args,stdio){
 const child=spawn(exe,args,{stdio,windowsHide:true})
 let fail
 child.on('error',e=>{fail=e})
 const ended=new Promise(resolve=>child.once('close',code=>resolve({code,fail})))
 return {child,ended}
}
async function* frames(file,keep,layout=center,stream='V:0'){
 if (!Array.isArray(keep)||!keep.length) throw Error('Missing keep ranges')
 let expected=0,last=0
 for(const [a,b] of keep){
  if(!Number.isSafeInteger(a)||!Number.isSafeInteger(b)||a<last||b<=a) throw Error('Invalid keep ranges')
  expected+=b-a;last=b
 }
 const select='select='+keep.map(([a,b])=>'between(n\\,'+a+'\\,'+(b-1)+')').join('+')
 const filter=['setpts=PTS-STARTPTS','fps=25',select,'setpts=N/(25*TB)',layout,'setsar=1','format=rgba'].join(',')
 const {child,ended}=launch('ffmpeg',['-nostdin','-v','error','-xerror','-threads',threads,'-filter_threads',threads,'-i',file,'-map','0:'+stream,'-an','-vf',filter,'-fps_mode','passthrough','-threads','1','-f','rawvideo','pipe:1'],['ignore','pipe','inherit'])
 const cv=createCanvas(W,H),ctx=cv.getContext('2d')
 let i=0,used=0,r=0,source=keep[0][0]
 const pixels=new ImageData(new Uint8ClampedArray(bytes),W,H)
 try {
  for await(const chunk of child.stdout){
   let p=0
   while(p<chunk.length){
    const count=Math.min(chunk.length-p,bytes-used)
    pixels.data.set(chunk.subarray(p,p+count),used);p+=count;used+=count
    if(used===bytes){
     ctx.reset();ctx.putImageData(pixels,0,0)
     yield {canvas:cv,i,source}
     i++;source++;used=0
     if(source>=keep[r][1]&&r<keep.length-1){r++;source=keep[r][0]}
    }
   }
  }
  const {code,fail}=await ended
  if(fail)throw fail
  if(code!==0||used!==0||i!==expected)throw Error('Incomplete decode: '+code+' '+i+'/'+expected+' frames')
 }finally{if(child.exitCode===null)child.kill()}
}
function encoder(file,gpu=false){
 const binary=path.join(home,'ffmpeg-gpu.exe');gpu=!!gpu&&fs.existsSync(binary)
 const codec=gpu?['-c:v','h264_nvenc','-preset','p5','-tune','hq','-rc','vbr','-cq','17','-b:v','0','-maxrate','22M','-bufsize','44M']:['-c:v','libx264','-preset','veryfast','-crf','16','-threads',threads]
 const {child,ended}=launch(gpu?binary:'ffmpeg',['-y','-v','error','-filter_threads',threads,'-f','rawvideo','-pix_fmt','rgba','-video_size','1080x1920','-framerate','25','-i','pipe:0','-an','-vf','scale=out_color_matrix=bt709:flags=bicubic+accurate_rnd,format=yuv420p',...codec,'-g','50','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709','-movflags','+faststart',file],['pipe','ignore','inherit'])
 let err
 child.stdin.on('error',e=>{err=e})
 return {
  async write(canvas){
   if(err)throw err
   if(canvas.width!==W||canvas.height!==H||child.stdin.destroyed)throw Error('Bad frame or closed pipe')
   // Await each write, including partial writes, before reusing the source canvas.
   await new Promise((ok,bad)=>child.stdin.write(canvas.data(),e=>e?bad(e):ok()))
  },
  async finish(){child.stdin.end();const {code,fail}=await ended;if(fail||err||code!==0)throw fail||err||Error('Encode exit '+code)},
  abort(){child.stdin.destroy();child.kill()}
 }
}
module.exports={frames,encoder}
