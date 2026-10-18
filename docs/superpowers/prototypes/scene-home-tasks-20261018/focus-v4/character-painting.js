// One connected painting, gently deformed at the neck and shoulders. No separated arm sprite.
// This is a small 2D gesture study, not a 3D turn or an eye-tracking rig.
window.createCharacterPainting = async function(canvas, fallback) {
  await fallback.decode();
  const gl=canvas.getContext('webgl',{alpha:true,antialias:true,premultipliedAlpha:true,preserveDrawingBuffer:false});
  if(!gl)return null;
  const vertex=`
    attribute vec2 aPosition;
    varying vec2 vUV;
    uniform vec3 uGesture;
    void main(){
      vUV=aPosition;
      vec2 size=vec2(685.,950.);
      vec2 p=aPosition*size;
      float head=(1.-smoothstep(190.,290.,p.y))*smoothstep(275.,350.,p.x);
      float upper=(1.-smoothstep(430.,830.,p.y))*smoothstep(170.,340.,p.x);
      float hair=smoothstep(190.,310.,p.y)*(1.-smoothstep(630.,820.,p.y))*(1.-smoothstep(260.,390.,p.x));
      vec2 neck=vec2(431.,238.);
      vec2 h=p-neck;
      float angle=uGesture.x*.095;
      vec2 turned=vec2(cos(angle)*h.x-sin(angle)*h.y,sin(angle)*h.x+cos(angle)*h.y);
      // A modest width change suggests a slight turn without cutting the head from the neck.
      turned.x*=1.-.025*uGesture.x;
      p+=head*(turned-h+vec2(3.2,-.7)*uGesture.x);
      p+=vec2(10.,3.0)*uGesture.y*upper;
      p+=vec2(2.2,1.2)*uGesture.z*hair;
      gl_Position=vec4(p.x/size.x*2.-1.,1.-p.y/size.y*2.,0.,1.);
    }`;
  const fragment=`precision mediump float; varying vec2 vUV; uniform sampler2D uImage; void main(){gl_FragColor=texture2D(uImage,vUV);}`;
  function shader(kind,source){const s=gl.createShader(kind);gl.shaderSource(s,source);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s));return s;}
  const program=gl.createProgram();gl.attachShader(program,shader(gl.VERTEX_SHADER,vertex));gl.attachShader(program,shader(gl.FRAGMENT_SHADER,fragment));gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));gl.useProgram(program);
  const vertices=[],cols=40,rows=56;
  for(let y=0;y<rows;y++)for(let x=0;x<cols;x++){
    const x0=x/cols,x1=(x+1)/cols,y0=y/rows,y1=(y+1)/rows;
    vertices.push(x0,y0,x1,y0,x0,y1,x1,y0,x1,y1,x0,y1);
  }
  const buffer=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,buffer);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(vertices),gl.STATIC_DRAW);
  const a=gl.getAttribLocation(program,'aPosition');gl.enableVertexAttribArray(a);gl.vertexAttribPointer(a,2,gl.FLOAT,false,0,0);
  const texture=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,texture);
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,true);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);
  gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,fallback);
  const gesture=gl.getUniformLocation(program,'uGesture');
  gl.viewport(0,0,canvas.width,canvas.height);gl.clearColor(0,0,0,0);
  let lost=false;
  function draw(head,body,hair){if(lost)return;gl.uniform3f(gesture,head,body,hair);gl.clear(gl.COLOR_BUFFER_BIT);gl.drawArrays(gl.TRIANGLES,0,vertices.length/2);}
  draw(0,0,0);fallback.hidden=true;canvas.style.visibility='visible';
  canvas.addEventListener('webglcontextlost',event=>{event.preventDefault();lost=true;fallback.hidden=false;canvas.style.visibility='hidden';canvas.dataset.renderer='static-fallback';});
  canvas.dataset.renderer='connected-mesh';
  return {draw};
};
