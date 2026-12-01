/* Actual recovered samples and cameras, one demand-driven GPU draw per layer.
   No generated surface. The exported HTML embeds this runtime and its data. */
(() => {
  'use strict';
  const {points,cameras,kind='sparse'}=JSON.parse(document.getElementById('model').textContent);
  const get=id=>document.getElementById(id),canvas=get('c'),host=canvas.parentElement;
  const clamp=(v,a,b)=>Math.max(a,Math.min(b,v)),sub=(a,b)=>a.map((v,i)=>v-b[i]);
  const norm=a=>{const n=Math.hypot(...a)||1;return a.map(v=>v/n);};
  const dot=(a,b)=>a.reduce((sum,v,i)=>sum+v*b[i],0);
  const validPoints=points.filter(p=>p.length>=6&&p.slice(0,6).every(Number.isFinite));
  let yaw=.28,pitch=-.12,zoom=1,pan=[0,0],selected=-1,frame=0,disposed=false,width=1,height=1;
  let activePointer=null,previousPointer=null,moved=0,showCameras=true,showCloud=true,sourceBasis=null,sourceCamera=null,showSource=false;
  let hits=[],gl,contextExtension,program,pointBuffer,lineBuffer,attribute={},uniform={},pointCount=0,lineCount=0,gpuReady=false;
  const buffers=[],shaders=[];
  const center=[0,1,2].map(axis=>{const values=validPoints.map(p=>p[axis]).sort((a,b)=>a-b);return values[Math.floor(values.length/2)]||0;});
  const radii=validPoints.map(p=>Math.hypot(...sub(p,center).slice(0,3))).sort((a,b)=>a-b);
  const radius=Math.max(.001,radii[Math.floor(radii.length*.975)]||1);
  const dpr=()=>Math.min(1.75,devicePixelRatio||1);
  get('kind').textContent=kind==='dense'?'多视角点云':'稀疏三维重建';
  get('status').textContent=`${validPoints.length.toLocaleString()} 个点 · ${cameras.length} 个注册相机`;
  get('sources').disabled=!cameras.length;
  const sourceItems=cameras.map((camera,index)=>{
    const button=document.createElement('button'),label=document.createElement('span');
    button.type='button';button.setAttribute('role','option');button.setAttribute('aria-selected','false');
    label.textContent=`${index+1} · ${camera.name}`;button.append(label);
    button.addEventListener('click',()=>{choose(index);closeSources(true);});return button;
  });
  get('source-menu').replaceChildren(...sourceItems);
  function closeSources(focus=false){get('source-menu').hidden=true;get('sources').setAttribute('aria-expanded','false');if(focus)get('sources').focus();}
  get('sources').addEventListener('click',()=>{const open=get('source-menu').hidden;get('source-menu').hidden=!open;get('sources').setAttribute('aria-expanded',String(open));if(open)(sourceItems[selected]||sourceItems[0])?.focus();});
  get('source-menu').addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeSources(true);return;}
    const index=sourceItems.indexOf(document.activeElement),delta=event.key==='ArrowDown'?1:event.key==='ArrowUp'?-1:0;
    if(delta){event.preventDefault();sourceItems[(index+delta+sourceItems.length)%sourceItems.length]?.focus();}
    else if(event.key==='Home'||event.key==='End'){event.preventDefault();sourceItems[event.key==='Home'?0:sourceItems.length-1]?.focus();}
  });
  document.addEventListener('pointerdown',event=>{if(!event.target.closest('.source-control'))closeSources();});
  const closePhoto=()=>{get('photo').hidden=true;orbit();schedule();get('sources').focus({preventScroll:true});};
  get('close-photo').addEventListener('click',closePhoto);
  document.addEventListener('keydown',event=>{if(event.key!=='Escape')return;
    if(!get('source-menu').hidden){event.preventDefault();closeSources(true);}
    else if(!get('photo').hidden){event.preventDefault();closePhoto();}});
  function choose(value){
    selected=value;const camera=cameras[selected];get('photo').hidden=!camera;
    sourceItems.forEach((button,index)=>button.setAttribute('aria-selected',String(index===selected)));
    get('source-name').textContent=camera?`${selected+1} · ${camera.name}`:'源视角';
    if(camera){get('photo-image').src=camera.image;get('source-overlay').src=camera.image;get('photo-name').textContent=camera.name;}
    get('compare').disabled=!cameraParameters(camera);if(get('compare').disabled)showSource=false;
    if(sourceCamera)alignSource();
    updateLines();schedule();
  }
  function cameraParameters(camera){
    if(!camera?.projection_supported||!camera.rotation||!camera.projection)return null;
    const {model,width,height,params:p}=camera.projection;
    if(!['SIMPLE_PINHOLE','PINHOLE','SIMPLE_RADIAL','RADIAL','OPENCV','FULL_OPENCV'].includes(model))return null;
    const simple=model.startsWith('SIMPLE')||model==='RADIAL';
    const intrinsic=simple?[p[0],p[0],p[1],p[2]]:p.slice(0,4),distortion=Array(8).fill(0);
    if(model==='SIMPLE_RADIAL')distortion[0]=p[3];
    if(model==='RADIAL'){distortion[0]=p[3];distortion[1]=p[4];}
    if(model==='OPENCV'||model==='FULL_OPENCV')distortion.splice(0,model==='FULL_OPENCV'?8:4,...p.slice(4));
    return {intrinsic,distortion,width,height};
  }
  function sourceFit(parameters){
    const aspect=parameters.width/parameters.height,view=width/height;
    return aspect>view?[.88,.88*view/aspect]:[.88*aspect/view,.88];
  }
  function sourceProjection(point){
    const camera=sourceCamera,parameters=cameraParameters(camera);
    if(!parameters)return null;
    const relative=sub(point,camera.position).slice(0,3);
    const q=camera.rotation.map(axis=>dot(relative,axis));
    if(q[2]<=.0001)return null;
    const x=q[0]/q[2],y=q[1]/q[2],r2=x*x+y*y;
    const [k1,k2,p1,p2,k3,k4,k5,k6]=parameters.distortion;
    const radial=(1+r2*(k1+r2*(k2+r2*k3)))/(1+r2*(k4+r2*(k5+r2*k6)));
    const distorted=[x*radial+2*p1*x*y+p2*(r2+2*x*x),y*radial+p1*(r2+2*y*y)+2*p2*x*y];
    const [fx,fy,cx,cy]=parameters.intrinsic,fit=sourceFit(parameters);
    return [(((distorted[0]*fx+cx)/parameters.width*2-1)*fit[0]*zoom+pan[0]+1)*width/2,
      (1-((1-(distorted[1]*fy+cy)/parameters.height*2)*fit[1]*zoom+pan[1]))*height/2,q[2]];
  }
  function rotation(p){
    let original=sub(p,center).slice(0,3);
    if(sourceBasis)original=sourceBasis.map(axis=>dot(original,axis));
    const cy=Math.cos(yaw),sy=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch);
    const x=cy*original[0]+sy*original[2],z=-sy*original[0]+cy*original[2];
    return [x,cp*original[1]-sp*z,sp*original[1]+cp*z];
  }
  function project(p){
    if(sourceCamera)return sourceProjection(p);
    const q=rotation(p).map(v=>v/radius),distance=4.2-q[2],scale=3.0*zoom;
    return distance>.1?[(q[0]*scale/distance/(width/height)+pan[0]+1)*width/2,(1-q[1]*scale/distance-pan[1])*height/2,distance]:null;
  }
  function compile(type,source){const shader=gl.createShader(type);shaders.push(shader);gl.shaderSource(shader,source);gl.compileShader(shader);if(!gl.getShaderParameter(shader,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(shader));return shader;}
  function setupGPU(){
    gl=canvas.getContext('webgl',{alpha:true,antialias:true,premultipliedAlpha:false,powerPreference:'low-power'});
    if(!gl)return false;
    contextExtension=gl.getExtension('WEBGL_lose_context');
    const vertex=compile(gl.VERTEX_SHADER,`
      attribute vec3 a_position;attribute vec3 a_color;
      uniform vec3 u_center;uniform float u_radius;uniform mat3 u_basis;uniform vec2 u_angles;
      uniform vec2 u_pan;uniform float u_aspect;uniform float u_zoom;uniform float u_pixel;uniform float u_size;
      uniform float u_source;uniform mat3 u_camera;uniform vec3 u_cameraPosition;
      uniform vec4 u_intrinsic;uniform vec4 u_distortion1;uniform vec4 u_distortion2;
      uniform vec2 u_sensor;uniform vec2 u_fit;uniform float u_sourceFar;
      varying vec3 v_color;varying float v_visible;
      void main(){vec3 p=u_basis*(a_position-u_center)/u_radius;
        float cy=cos(u_angles.x),sy=sin(u_angles.x),cp=cos(u_angles.y),sp=sin(u_angles.y);
        p=vec3(cy*p.x+sy*p.z,p.y,-sy*p.x+cy*p.z);p=vec3(p.x,cp*p.y-sp*p.z,sp*p.y+cp*p.z);
        float depth=4.2-p.z;float scale=3.0*u_zoom/max(.1,depth);
        gl_Position=vec4(p.x*scale/u_aspect+u_pan.x,p.y*scale+u_pan.y,clamp((depth-4.2)/10.0,-.95,.95),1.0);
        gl_PointSize=clamp(u_size*u_pixel*u_zoom*4.2/max(.1,depth),1.0,14.0*u_pixel);
        v_visible=step(.1,depth);v_color=a_color;
        if(u_source>.5){vec3 q=u_camera*(a_position-u_cameraPosition);float z=max(.00001,q.z);
          vec2 n=q.xy/z;float r2=dot(n,n);
          float radial=(1.0+r2*(u_distortion1.x+r2*(u_distortion1.y+r2*u_distortion2.x)))
            /(1.0+r2*(u_distortion2.y+r2*(u_distortion2.z+r2*u_distortion2.w)));
          vec2 uv=n*radial+vec2(2.0*u_distortion1.z*n.x*n.y+u_distortion1.w*(r2+2.0*n.x*n.x),
            u_distortion1.z*(r2+2.0*n.y*n.y)+2.0*u_distortion1.w*n.x*n.y);
          uv=(uv*u_intrinsic.xy+u_intrinsic.zw)/u_sensor;
          vec2 screen=(vec2(uv.x,1.0-uv.y)*2.0-1.0)*u_fit*u_zoom+u_pan;
          gl_Position=vec4(screen,2.0*log(1.0+z)/log(1.0+u_sourceFar)-1.0,1.0);
          gl_PointSize=clamp(u_size*u_pixel*u_zoom,1.0,14.0*u_pixel);
          v_visible=step(.0001,q.z);
        }
      }`);
    const fragment=compile(gl.FRAGMENT_SHADER,`
      precision mediump float;varying vec3 v_color;varying float v_visible;uniform float u_points;
      void main(){if(v_visible<.5)discard;float alpha=1.0;
        if(u_points>.5){float r=length(gl_PointCoord*2.0-1.0);if(r>1.0)discard;alpha=1.0-smoothstep(.72,1.0,r);}
        gl_FragColor=vec4(v_color,alpha);
      }`);
    program=gl.createProgram();gl.attachShader(program,vertex);gl.attachShader(program,fragment);gl.linkProgram(program);
    if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));
    for(const name of ['position','color'])attribute[name]=gl.getAttribLocation(program,'a_'+name);
    for(const name of ['center','radius','basis','angles','pan','aspect','zoom','pixel','size','points','source','camera','cameraPosition','intrinsic','distortion1','distortion2','sensor','fit','sourceFar'])uniform[name]=gl.getUniformLocation(program,'u_'+name);
    const vertices=new Float32Array(validPoints.length*6);validPoints.forEach((point,index)=>{vertices.set(point.slice(0,3),index*6);vertices.set(point.slice(3,6).map(v=>clamp(v/255,0,1)),index*6+3);});
    pointBuffer=gl.createBuffer();buffers.push(pointBuffer);gl.bindBuffer(gl.ARRAY_BUFFER,pointBuffer);gl.bufferData(gl.ARRAY_BUFFER,vertices,gl.STATIC_DRAW);pointCount=validPoints.length;
    lineBuffer=gl.createBuffer();buffers.push(lineBuffer);updateLines();
    gl.clearColor(0,0,0,0);gl.enable(gl.DEPTH_TEST);gl.depthFunc(gl.LEQUAL);gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);
    canvas.dataset.renderer='webgl';return true;
  }
  function updateLines(){
    if(!gl||!lineBuffer)return;const data=[];
    cameras.forEach((camera,index)=>{
      if(!camera.position||camera.corners?.length!==4)return;
      if(sourceCamera&&index===selected)return;
      const color=index===selected?[.72,.86,.92]:[.30,.40,.46];
      const add=p=>data.push(...p,...color);
      camera.corners.forEach((corner,j)=>{add(camera.position);add(corner);add(corner);add(camera.corners[(j+1)%4]);});
    });
    gl.bindBuffer(gl.ARRAY_BUFFER,lineBuffer);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(data),gl.DYNAMIC_DRAW);lineCount=data.length/6;
  }
  function bind(buffer){gl.bindBuffer(gl.ARRAY_BUFFER,buffer);for(const [name,offset] of [['position',0],['color',12]]){gl.enableVertexAttribArray(attribute[name]);gl.vertexAttribPointer(attribute[name],3,gl.FLOAT,false,24,offset);}}
  function drawGPU(){
    gl.viewport(0,0,width,height);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);gl.useProgram(program);
    gl.uniform3fv(uniform.center,center);gl.uniform1f(uniform.radius,radius);
    const basis=sourceBasis?sourceBasis[0].map((_,i)=>sourceBasis.map(row=>row[i])).flat():[1,0,0,0,1,0,0,0,1];
    gl.uniformMatrix3fv(uniform.basis,false,basis);gl.uniform2f(uniform.angles,yaw,pitch);gl.uniform2fv(uniform.pan,pan);
    gl.uniform1f(uniform.aspect,width/height);gl.uniform1f(uniform.zoom,zoom);gl.uniform1f(uniform.pixel,dpr());
    gl.uniform1f(uniform.size,kind==='dense'?1.6:2.3);
    const projection=cameraParameters(sourceCamera);
    gl.uniform1f(uniform.source,projection?1:0);
    if(projection){
      gl.uniformMatrix3fv(uniform.camera,false,sourceCamera.rotation[0].map((_,i)=>sourceCamera.rotation.map(row=>row[i])).flat());
      gl.uniform3fv(uniform.cameraPosition,sourceCamera.position);gl.uniform4fv(uniform.intrinsic,projection.intrinsic);
      gl.uniform4fv(uniform.distortion1,projection.distortion.slice(0,4));gl.uniform4fv(uniform.distortion2,projection.distortion.slice(4));
      gl.uniform2f(uniform.sensor,projection.width,projection.height);gl.uniform2fv(uniform.fit,sourceFit(projection));
      gl.uniform1f(uniform.sourceFar,Math.max(.001,Math.hypot(...sub(sourceCamera.position,center))+radii.at(-1)+.18));
    }
    if(showCloud){bind(pointBuffer);gl.uniform1f(uniform.points,1);gl.drawArrays(gl.POINTS,0,pointCount);}
    if(showCameras){bind(lineBuffer);gl.uniform1f(uniform.points,0);gl.drawArrays(gl.LINES,0,lineCount);}
  }
  let fallback;
  function drawFallback(){
    if(!fallback)return;const ctx=fallback;
    ctx.clearRect(0,0,width,height);
    if(showCloud){const sample=validPoints.filter((_,i)=>i%Math.max(1,Math.ceil(validPoints.length/20000))===0).map(p=>[project(p),p]).filter(v=>v[0]).sort((a,b)=>b[0][2]-a[0][2]);
      for(const [p,color] of sample){ctx.fillStyle=`rgb(${color[3]},${color[4]},${color[5]})`;ctx.fillRect(p[0]-dpr(),p[1]-dpr(),2*dpr(),2*dpr());}}
    if(showCameras)for(const [i,camera] of cameras.entries()){
      if(sourceCamera&&i===selected)continue;
      const a=project(camera.position),corners=camera.corners.map(project);if(!a||corners.some(p=>!p))continue;
      ctx.strokeStyle=i===selected?'#b8dbe9':'#506875';ctx.lineWidth=dpr();ctx.beginPath();
      corners.forEach((p,j)=>{ctx.moveTo(a[0],a[1]);ctx.lineTo(p[0],p[1]);ctx.lineTo(corners[(j+1)%4][0],corners[(j+1)%4][1]);});ctx.stroke();
    }
  }
  function draw(){frame=0;if(disposed||document.hidden)return;
    if(gpuReady&&gl&&!gl.isContextLost())drawGPU();else drawFallback();
    hits=showCameras?cameras.map((camera,index)=>{const p=project(camera.position);return p?[p[0]/dpr(),p[1]/dpr(),index]:null;}).filter(Boolean):[];
    canvas.dataset.yaw=yaw.toFixed(4);canvas.dataset.zoom=zoom.toFixed(4);canvas.dataset.projection=sourceCamera?'source':'orbit';
    const parameters=cameraParameters(sourceCamera),overlay=get('source-overlay');
    overlay.hidden=!showSource||!parameters;get('compare').setAttribute('aria-pressed',String(!overlay.hidden));
    if(!overlay.hidden){const fit=sourceFit(parameters),ratio=dpr();
      overlay.style.width=width*fit[0]*zoom/ratio+'px';overlay.style.height=height*fit[1]*zoom/ratio+'px';
      overlay.style.left=(width*(1+pan[0]-fit[0]*zoom)/2)/ratio+'px';
      overlay.style.top=(height*(1-pan[1]-fit[1]*zoom)/2)/ratio+'px';}
  }
  function schedule(){if(!frame&&!disposed&&!document.hidden)frame=requestAnimationFrame(draw);}
  function resize(){const rect=host.getBoundingClientRect();width=Math.max(1,Math.round(rect.width*dpr()));height=Math.max(1,Math.round(rect.height*dpr()));if(canvas.width!==width||canvas.height!==height){canvas.width=width;canvas.height=height;}if(fallback&&(fallback.canvas.width!==width||fallback.canvas.height!==height)){fallback.canvas.width=width;fallback.canvas.height=height;}schedule();}
  function orbit(){const aligned=Boolean(sourceCamera);sourceCamera=null;showSource=false;get('align').setAttribute('aria-pressed','false');if(aligned)updateLines();}
  function reset(){yaw=.28;pitch=-.12;zoom=1;pan=[0,0];sourceBasis=null;orbit();schedule();}
  canvas.addEventListener('pointerdown',event=>{if(event.button!==0&&event.button!==1)return;activePointer=event.pointerId;previousPointer=[event.clientX,event.clientY];moved=0;canvas.setPointerCapture(event.pointerId);canvas.focus({preventScroll:true});});
  canvas.addEventListener('pointermove',event=>{if(activePointer!==event.pointerId||!previousPointer)return;const dx=event.clientX-previousPointer[0],dy=event.clientY-previousPointer[1];moved+=Math.abs(dx)+Math.abs(dy);
    if(event.shiftKey||event.buttons===4){pan[0]+=dx/host.clientWidth*2;pan[1]-=dy/host.clientHeight*2;}
    else{orbit();yaw+=dx*.006;pitch=clamp(pitch-dy*.006,-1.5,1.5);}previousPointer=[event.clientX,event.clientY];schedule();});
  canvas.addEventListener('pointerup',event=>{if(activePointer===event.pointerId&&moved<5){const rect=canvas.getBoundingClientRect(),x=event.clientX-rect.left,y=event.clientY-rect.top;const hit=hits.map(p=>[Math.hypot(x-p[0],y-p[1]),p[2]]).sort((a,b)=>a[0]-b[0])[0];if(hit&&hit[0]<16)choose(hit[1]);}activePointer=null;previousPointer=null;});
  for(const event of ['pointercancel','lostpointercapture'])canvas.addEventListener(event,()=>{activePointer=null;previousPointer=null;});
  canvas.addEventListener('wheel',event=>{event.preventDefault();const delta=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?host.clientHeight:1);zoom=clamp(zoom*Math.exp(-clamp(delta,-250,250)*.0015),.15,12);schedule();},{passive:false});
  canvas.addEventListener('keydown',event=>{let used=true;switch(event.key){case 'ArrowLeft':orbit();yaw-=.08;break;case 'ArrowRight':orbit();yaw+=.08;break;case 'ArrowUp':orbit();pitch=clamp(pitch+.06,-1.5,1.5);break;case 'ArrowDown':orbit();pitch=clamp(pitch-.06,-1.5,1.5);break;case '+':case '=':zoom=clamp(zoom*1.15,.15,12);break;case '-':zoom=clamp(zoom/1.15,.15,12);break;case 'Home':case '0':reset();break;default:used=false;}if(used){event.preventDefault();schedule();}});
  get('cameras').addEventListener('click',()=>{showCameras=!showCameras;get('cameras').setAttribute('aria-pressed',String(showCameras));schedule();});
  get('cloud').addEventListener('click',()=>{showCloud=!showCloud;get('cloud').setAttribute('aria-pressed',String(showCloud));schedule();});
  get('reset').addEventListener('click',reset);
  function alignSource(){const camera=cameras[selected];if(!camera)return;
    const right=norm(sub(camera.corners[1],camera.corners[0])),up=norm(sub(camera.corners[0],camera.corners[3]));
    const front=norm(sub(camera.position,camera.corners.reduce((a,p)=>a.map((v,i)=>v+p[i]/4),[0,0,0])));
    sourceBasis=[right,up,front];sourceCamera=cameraParameters(camera)?camera:null;
    yaw=pitch=0;pan=[0,0];zoom=1;get('align').setAttribute('aria-pressed','true');updateLines();schedule();
  }
  get('align').addEventListener('click',alignSource);
  get('compare').addEventListener('click',()=>{if(!sourceCamera)alignSource();showSource=!showSource;schedule();});
  function initialize(){
    try{gpuReady=setupGPU();}catch(error){gpuReady=false;console.warn('Point cloud GPU initialization:',error.message);}
    if(!gpuReady){
      if(!fallback){const replacement=document.createElement('canvas');replacement.setAttribute('aria-hidden','true');replacement.style.pointerEvents='none';host.prepend(replacement);fallback=replacement.getContext('2d');}
      canvas.style.opacity='0';canvas.dataset.renderer='canvas2d';get('render-status').textContent=validPoints.length>20000?'显示采样 · GPU不可用':'GPU不可用';
    }else{canvas.style.opacity='';fallback?.canvas.remove();fallback=null;get('render-status').textContent='';}
  }
  initialize();
  canvas.addEventListener('webglcontextlost',event=>{event.preventDefault();gpuReady=false;get('render-status').textContent='图形上下文已中断';});
  canvas.addEventListener('webglcontextrestored',()=>{if(disposed)return;buffers.length=shaders.length=0;initialize();schedule();});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)schedule();else{cancelAnimationFrame(frame);frame=0;}});
  const observer=new ResizeObserver(resize);observer.observe(host);resize();
  window.addEventListener('pagehide',()=>{disposed=true;observer.disconnect();cancelAnimationFrame(frame);if(gl){buffers.forEach(buffer=>gl.deleteBuffer(buffer));shaders.forEach(shader=>gl.deleteShader(shader));if(program)gl.deleteProgram(program);contextExtension?.loseContext();}});
  window.addEventListener('pageshow',event=>{if(!event.persisted||!disposed)return;disposed=false;frame=0;buffers.length=shaders.length=0;
    if(gl?.isContextLost())contextExtension?.restoreContext();else if(gl)initialize();
    observer.observe(host);resize();});
})();
