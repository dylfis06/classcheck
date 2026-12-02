const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context=vm.createContext({});
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname,'../app/map-picker.js'),'utf8'),context);
for(const zoom of [2,13,19])for(const [lat,lon]of [[40.5,-74.25],[0,0],[-33.8,151.2],[80,-179.9]]){
  const result=vm.runInContext(`(()=>{const map={zoom:${zoom}};const p=MapPicker.prototype.project.call(map,${lat},${lon});return MapPicker.prototype.unproject.call(map,p.x,p.y);})()`,context);
  assert.ok(Math.abs(result.lat-lat)<1e-7);assert.ok(Math.abs(result.lon-lon)<1e-7);
}
process.stdout.write('Map pin projection round trips passed.\n');
