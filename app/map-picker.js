/* Small OSM raster tile picker. Requests only visible tiles; browser cache is retained. */
class MapPicker {
  constructor(root, onPin) {
    this.root = root; this.tiles = root.querySelector('.map-tiles'); this.pin = root.querySelector('.map-pin'); this.onPin = onPin;
    this.lat = 20; this.lon = 0; this.zoom = 2; this.selected = null; this.drag = null; this.images = new Map();
    new ResizeObserver(() => this.render()).observe(root);
    root.addEventListener('pointerdown', e => {
      if (e.target.closest('button,a')) return;
      this.drag = {x:e.clientX,y:e.clientY,center:this.project(this.lat,this.lon),moved:false}; root.setPointerCapture(e.pointerId);
    });
    root.addEventListener('pointermove', e => {
      if (!this.drag) return;
      const dx=e.clientX-this.drag.x, dy=e.clientY-this.drag.y;
      if (Math.hypot(dx,dy)>5) this.drag.moved=true;
      if (this.drag.moved) { const point=this.unproject(this.drag.center.x-dx,this.drag.center.y-dy); this.lat=point.lat;this.lon=point.lon;this.render(); }
    });
    root.addEventListener('pointerup', e => {
      if (!this.drag) return;
      if (!this.drag.moved) { const r=root.getBoundingClientRect(), c=this.project(this.lat,this.lon); const point=this.unproject(c.x+e.clientX-r.left-r.width/2,c.y+e.clientY-r.top-r.height/2); this.select(point.lat,point.lon); }
      this.drag=null;
    });
    root.addEventListener('pointercancel',()=>{this.drag=null;});
    root.addEventListener('keydown', e => {
      if (e.target !== root) return;
      const deltas={ArrowLeft:[-100,0],ArrowRight:[100,0],ArrowUp:[0,-100],ArrowDown:[0,100]};
      if (deltas[e.key]) { e.preventDefault(); const c=this.project(this.lat,this.lon),d=deltas[e.key],p=this.unproject(c.x+d[0],c.y+d[1]); this.lat=p.lat;this.lon=p.lon;this.render(); }
      if (e.key==='Enter') {e.preventDefault();this.select(this.lat,this.lon);}
    });
    root.querySelector('#map-zoom-in').onclick=()=>this.setZoom(this.zoom+1);
    root.querySelector('#map-zoom-out').onclick=()=>this.setZoom(this.zoom-1);
  }
  project(lat,lon) {const n=256*2**this.zoom,s=Math.sin(Math.max(-85.0511,Math.min(85.0511,lat))*Math.PI/180);return{x:(lon+180)/360*n,y:(.5-Math.log((1+s)/(1-s))/(4*Math.PI))*n};}
  unproject(x,y) {const n=256*2**this.zoom;return{lon:((x/n*360)%360+360)%360-180,lat:Math.max(-85.0511,Math.min(85.0511,Math.atan(Math.sinh(Math.PI*(1-2*y/n)))*180/Math.PI))};}
  setZoom(zoom) {this.zoom=Math.max(2,Math.min(19,zoom));this.render();}
  set(lat,lon,zoom=16) {if(Number.isFinite(lat)&&Number.isFinite(lon)){this.lat=lat;this.lon=lon;this.zoom=zoom;this.selected={lat,lon};}else{this.lat=20;this.lon=0;this.zoom=2;this.selected=null;}this.render();}
  select(lat,lon) {this.selected={lat,lon};this.render();this.onPin(lat,lon);}
  render() {
    const w=this.root.clientWidth,h=this.root.clientHeight;if(!w||!h||!this.root.getClientRects().length)return;
    const c=this.project(this.lat,this.lon),left=c.x-w/2,top=c.y-h/2,count=2**this.zoom,needed=new Set();
    for(let y=Math.floor(top/256);y<=Math.floor((top+h)/256);y++)for(let x=Math.floor(left/256);x<=Math.floor((left+w)/256);x++){
      if(y<0||y>=count)continue;const tx=((x%count)+count)%count,key=`${this.zoom}/${x}/${y}`;needed.add(key);
      let img=this.images.get(key);if(!img){img=document.createElement('img');img.alt='';img.draggable=false;img.referrerPolicy='origin';img.src=`https://tile.openstreetmap.org/${this.zoom}/${tx}/${y}.png`;img.onerror=()=>{document.getElementById('map-hint').textContent='Map tiles unavailable. Address search and manual coordinates can still be used.';};this.images.set(key,img);this.tiles.append(img);}
      img.style.left=`${x*256-left}px`;img.style.top=`${y*256-top}px`;
    }
    for(const[key,img]of this.images)if(!needed.has(key)){img.remove();this.images.delete(key);}
    this.pin.hidden=!this.selected;if(this.selected){const p=this.project(this.selected.lat,this.selected.lon);this.pin.style.left=`${p.x-left}px`;this.pin.style.top=`${p.y-top}px`;}
  }
}
