// Independent OpenCV projection witnesses exercise the shipped offline viewer.
// Synthetic camera geometry is a projection oracle, not real-photo evidence.
const { chromium } = require('playwright');
const sharp = require('sharp');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { spawnSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const prepare = String.raw`
import base64,io,json,re,sys
from pathlib import Path
import cv2,numpy as np
from PIL import Image,ImageDraw
from photorecipelab.cloud_viewer import viewer_html
output=Path(sys.argv[1]);output.mkdir(parents=True,exist_ok=True)
R,_=cv2.Rodrigues(np.array([.31,-.46,.12],dtype=np.float64));C=np.array([.7,-.4,.6])
cases=[('SIMPLE_PINHOLE',[490,327,203]),('PINHOLE',[490,450,327,203]),
 ('SIMPLE_RADIAL',[490,327,203,.16]),('RADIAL',[490,327,203,.16,-.035]),
 ('OPENCV',[490,450,327,203,.16,-.035,.018,-.012]),
 ('FULL_OPENCV',[490,450,327,203,.16,-.035,.018,-.012,.009,.043,-.012,.004])]
samples=[(-.40,-.30,2,[250,65,25]),(-.10,-.32,4,[30,245,60]),(.22,-.28,3,[25,75,250]),
 (.40,-.10,8,[245,205,20]),(.26,.24,6,[225,25,225]),(-.04,.29,5,[20,220,220]),
 (-.36,.20,.05,[170,230,40]),(0.,0.,1,[240,125,30]),
 (.30,.10,.5,[250,120,200]),(.30,.10,80,[90,250,128]),
 (-.12,.10,.002,[150,90,250]),(-.12,.10,1500,[250,150,90]),
 (.12,-.12,5000,[175,250,45]),(-.1,.25,-2,[255,255,255])]
for model,p in cases:
 if model in ['SIMPLE_PINHOLE','SIMPLE_RADIAL','RADIAL']:
  fx=fy=p[0];cx,cy=p[1:3];d=np.zeros(5)
  if model!='SIMPLE_PINHOLE':d[0]=p[3]
  if model=='RADIAL':d[1]=p[4]
 else:
  fx,fy,cx,cy=p[:4];d=np.zeros(8 if model=='FULL_OPENCV' else 5)
  if model!='PINHOLE':d[:4]=p[4:8]
  if model=='FULL_OPENCV':d[4:]=p[8:12]
 K=np.array([[fx,0,cx],[0,fy,cy],[0,0,1.]])
 camera_points=np.array([[x*z,y*z,z] for x,y,z,_ in samples]);world=camera_points@R+C
 # projectPoints independently applies world-to-camera Rodrigues R and t.
 rvec,_=cv2.Rodrigues(R);t=-R@C
 uv,_=cv2.projectPoints(world,rvec,t,K,d);uv=uv.reshape(-1,2)
 thumbnail=Image.new('RGB',(640,420),(10,14,18));draw=ImageDraw.Draw(thumbnail)
 for index,(u,v) in enumerate(uv):
  if index in [9,11,13]:continue
  draw.ellipse((u-5,v-5,u+5,v+5),fill=tuple(samples[index][3]))
 buffer=io.BytesIO();thumbnail.save(buffer,format='PNG')
 corners=cv2.undistortPoints(np.array([[[0.,0.]],[[640.,0.]],[[640.,420.]],[[0.,420.]]]),K,d).reshape(-1,2)
 corners=(np.column_stack([corners,np.ones(4)])@R*.18+C).tolist()
 camera={'name':model+' witness','position':C.tolist(),'rotation':R.tolist(),
  'right':R[0].tolist(),'up':(-R[1]).tolist(),'forward':R[2].tolist(),'corners':corners,
  'projection_supported':True,'projection':{'model':model,'width':640,'height':420,'params':p},
  'image':'data:image/png;base64,'+base64.b64encode(buffer.getvalue()).decode()}
 points=[[*point,*sample[3]] for point,sample in zip(world,samples)]
 (output/(model+'.html')).write_text(viewer_html(points,[camera],kind='sparse'))
 (output/(model+'.json')).write_text(json.dumps({'model':model,'camera':camera,'uv':uv.tolist(),
  'samples':samples,'hidden':[9,11,13],'oracle':'OpenCV projectPoints, nonidentity Rodrigues rotation and translation'}))
if len(sys.argv)>2:
 target=Path(sys.argv[2]);html=target.read_text();m=json.loads(re.search(r'<script id="model" type="application/json">(.*?)</script>',html,re.S).group(1))
 target.write_text(viewer_html(m['points'],m['cameras'],kind=m.get('kind','dense')))
print(json.dumps({'cases':len(cases),'R':R.tolist(),'translation':(-R@C).tolist(),'opencv':cv2.__version__}))
`;

async function main(output, realFile, { fallbackOnly = false } = {}) {
  await fs.mkdir(output, { recursive: true });
  const repo = path.resolve(__dirname, '..');
  const python = spawnSync(path.join(repo, '.venv/bin/python'), ['-c', prepare, output, ...(realFile ? [realFile] : [])],
    { cwd: repo, env: { ...process.env, PYTHONPATH: path.join(repo, 'apps/engine') }, encoding: 'utf8' });
  if (python.status !== 0) throw Error(python.stderr || python.stdout);
  const report = { oracle: JSON.parse(python.stdout), scope: fallbackOnly ? 'affected fallback and source boundaries' : 'six models, GPU and fallback', results: [], errors: [], cases: [] };
  const check = (name, pass, data = {}) => report.results.push({ name, result: pass ? 'PASS' : 'FAIL', ...data });
  const browser = await chromium.launch({ args: ['--use-angle=metal', '--enable-gpu'] });
  const settle = page => page.waitForTimeout(70);
  async function capture(page, name) {
    const bytes = await page.locator('#c').screenshot();
    await fs.writeFile(path.join(output, name + '.png'), bytes);
    return sharp(bytes).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  }
  function pixelCentroid(pixels, color, expected, radius = 5) {
    const { data, info } = pixels; let weight = 0, xSum = 0, ySum = 0, count = 0;
    for (let y = Math.max(0, Math.floor(expected[1] - radius)); y <= Math.min(info.height - 1, Math.ceil(expected[1] + radius)); y++) {
      for (let x = Math.max(0, Math.floor(expected[0] - radius)); x <= Math.min(info.width - 1, Math.ceil(expected[0] + radius)); x++) {
        const offset = (y * info.width + x) * 4;
        const distance = Math.hypot(...color.map((value, channel) => value - data[offset + channel]));
        if (distance < 100) {
          const match = 1 - distance / 100; weight += match; xSum += (x + .5) * match; ySum += (y + .5) * match; count++;
        }
      }
    }
    return count ? { center: [xSum / weight, ySum / weight], count,
      error: Math.hypot(xSum / weight - expected[0], ySum / weight - expected[1]) } : null;
  }
  const screenPoint = (uv, bounds) => {
    const sensorAspect = 640 / 420, viewAspect = bounds.width / bounds.height;
    const fit = sensorAspect > viewAspect ? [.88, .88 * viewAspect / sensorAspect] : [.88 * sensorAspect / viewAspect, .88];
    return [((uv[0] / 640 * 2 - 1) * fit[0] + 1) * bounds.width / 2,
      ((uv[1] / 420 * 2 - 1) * fit[1] + 1) * bounds.height / 2];
  };
  try {
    for (const model of ['SIMPLE_PINHOLE', 'PINHOLE', 'SIMPLE_RADIAL', 'RADIAL', 'OPENCV', 'FULL_OPENCV']) {
      const fixture = JSON.parse(await fs.readFile(path.join(output, model + '.json'), 'utf8'));
      const modelResult = { model, renderers: [] };
      for (const fallback of fallbackOnly ? [true] : [false, true]) {
        const page = await browser.newPage({ viewport: { width: 1100, height: 850 }, deviceScaleFactor: 1 });
        page.on('pageerror', error => report.errors.push(model + ': ' + error.message));
        page.on('console', message => { if (message.type() === 'error') report.errors.push(model + ': ' + message.text()); });
        if (fallback) await page.addInitScript(() => {
          const original = HTMLCanvasElement.prototype.getContext;
          HTMLCanvasElement.prototype.getContext = function (type, ...args) {
            return /^webgl/.test(type) ? null : original.call(this, type, ...args);
          };
          const clear = CanvasRenderingContext2D.prototype.clearRect, stroke = CanvasRenderingContext2D.prototype.stroke;
          window.__cloudFrameStrokes = 0;
          CanvasRenderingContext2D.prototype.clearRect = function (...args) { window.__cloudFrameStrokes = 0; return clear.apply(this, args); };
          CanvasRenderingContext2D.prototype.stroke = function (...args) { window.__cloudFrameStrokes++; return stroke.apply(this, args); };
        });
        await page.goto(pathToFileURL(path.join(output, model + '.html')).href);
        await page.waitForFunction(() => document.querySelector('#c')?.dataset.yaw);
        await page.locator('#sources').click(); await page.locator('#source-menu button').first().click();
        await page.locator('#align').click(); await settle(page);
        if (fallback) check(`${model} canvas2d: source camera never draws its own frustum`,
          await page.evaluate(() => window.__cloudFrameStrokes) === 0);
        await page.locator('#cameras').click(); await settle(page);
        const mode = fallback ? 'canvas2d' : 'webgl', bounds = await page.locator('#c').boundingBox();
        const pixels = await capture(page, model + '-' + mode);
        const found = [], hidden = [];
        for (let index = 0; index < fixture.samples.length; index++) {
          const expected = screenPoint(fixture.uv[index], bounds), color = fixture.samples[index][3];
          const observed = pixelCentroid(pixels, color, expected);
          if (fixture.hidden.includes(index)) hidden.push({ index, detected: Boolean(observed), expected, observed });
          else found.push({ index, expected, observed });
        }
        const maxError = Math.max(...found.map(item => item.observed?.error ?? Infinity));
        check(`${model} ${mode}: OpenCV witness pixels`, found.every(item => item.observed)
          && maxError <= (fallback ? 2 : 1.4), { max_error_px: maxError, found });
        check(`${model} ${mode}: negative depth rejected and near samples occlude far samples`, hidden.every(item => !item.detected), { hidden });
        check(`${model} ${mode}: actual source projection state`, await page.locator('#c').getAttribute('data-projection') === 'source');
        if (!fallback) {
          await page.locator('#compare').click(); await settle(page);
          const comparison = await capture(page, model + '-original-comparison');
          const comparisonPoints = found.map(item => ({ index: item.index,
            observed: pixelCentroid(comparison, fixture.samples[item.index][3], item.expected, 10) }));
          check(`${model}: original image pixels share OpenCV sensor fit`, comparisonPoints.every(item => item.observed && item.observed.error < 2.4),
            { comparison_points: comparisonPoints });
          await page.locator('#compare').click(); await settle(page);
        }
        modelResult.renderers.push({ mode, max_error_px: maxError, found, hidden });
        await page.close();
      }
      report.cases.push(modelResult);
    }
    if (realFile) {
      const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
      page.on('pageerror', error => report.errors.push('fossil: ' + error.message));
      await page.goto(pathToFileURL(path.resolve(realFile)).href);
      await page.waitForFunction(() => document.querySelector('#c')?.dataset.yaw);
      await page.locator('#sources').click(); await page.locator('#source-menu button').nth(3).click();
      await page.locator('#align').click(); await settle(page);
      check('actual fossil uses solved source projection', await page.locator('#c').getAttribute('data-projection') === 'source');
      await page.screenshot({ path: path.join(output, 'fossil-source-projection.png') });
      const initialFooter = await sharp(await page.locator('footer').screenshot()).raw().toBuffer();
      await page.locator('#compare').click(); await settle(page);
      check('actual fossil comparison displays its original source photograph', await page.locator('#source-overlay').isVisible()
        && await page.locator('#source-overlay').evaluate(image => image.complete && image.naturalWidth > 0)
        && await page.locator('#compare').getAttribute('aria-pressed') === 'true');
      await page.screenshot({ path: path.join(output, 'fossil-original-comparison.png') });
      const before = await page.locator('#source-overlay').boundingBox(), canvas = await page.locator('#c').boundingBox();
      await page.keyboard.down('Shift'); await page.mouse.move(canvas.x + 500, canvas.y + 320); await page.mouse.down();
      await page.mouse.move(canvas.x + 565, canvas.y + 345, { steps: 5 }); await page.mouse.up(); await page.keyboard.up('Shift'); await settle(page);
      const afterPan = await page.locator('#source-overlay').boundingBox();
      check('comparison and source projection share drag pan', Math.abs(afterPan.x - before.x - 65) < 1
        && Math.abs(afterPan.y - before.y - 25) < 1 && await page.locator('#c').getAttribute('data-projection') === 'source',
        { before, afterPan });
      await page.mouse.wheel(0, -120); await settle(page);
      const afterZoom = await page.locator('#source-overlay').boundingBox();
      const expectedZoom = Math.exp(.18);
      check('comparison and source projection share wheel zoom', Math.abs(afterZoom.width / afterPan.width - expectedZoom) < .002
        && Math.abs(afterZoom.height / afterPan.height - expectedZoom) < .002, { afterZoom });
      await page.screenshot({ path: path.join(output, 'fossil-comparison-panzoom.png') });
      const zoomedFooter = await sharp(await page.locator('footer').screenshot()).raw().toBuffer();
      check('enlarged source comparison stays clipped to the model viewport', initialFooter.equals(zoomedFooter));
      await page.locator('#close-photo').click(); await settle(page);
      check('source close hides photograph comparison and returns focus', await page.locator('#photo').isHidden()
        && await page.locator('#source-overlay').isHidden() && await page.locator('#compare').getAttribute('aria-pressed') === 'false'
        && await page.locator('#sources').evaluate(element => element === document.activeElement));
      report.close_projection = await page.locator('#c').getAttribute('data-projection');
      check('closing source photo returns to orbit projection', report.close_projection === 'orbit');
      await page.locator('#sources').click(); await page.locator('#source-menu button').nth(4).click();
      await page.locator('#compare').click(); await settle(page);
      await page.keyboard.press('Escape'); await settle(page);
      check('Escape dismisses real source photo and comparison', await page.locator('#photo').isHidden()
        && await page.locator('#source-overlay').isHidden());
      await page.locator('#sources').click(); await page.locator('#source-menu button').nth(4).click();
      await page.locator('#compare').click(); await settle(page);
      await page.mouse.move(canvas.x + 400, canvas.y + 300); await page.mouse.down();
      await page.mouse.move(canvas.x + 470, canvas.y + 330, { steps: 5 }); await page.mouse.up(); await settle(page);
      check('manual rotation leaves source projection and hides source comparison', await page.locator('#c').getAttribute('data-projection') === 'orbit'
        && await page.locator('#source-overlay').isHidden() && await page.locator('#align').getAttribute('aria-pressed') === 'false');
      await page.screenshot({ path: path.join(output, 'fossil-returned-orbit.png') });
      await page.close();
    }
    check('projection and comparison states have zero JavaScript errors', report.errors.length === 0, { errors: report.errors });
  } catch (error) { report.errors.push(error.stack); check('projection acceptance completes', false); }
  finally { await browser.close(); }
  report.result = report.results.some(item => item.result === 'FAIL') ? 'FAIL' : 'PASS';
  await fs.writeFile(path.join(output, 'cloud-projection-report.json'), JSON.stringify(report, null, 2) + '\n');
  console.log(JSON.stringify({ result: report.result, checks: report.results.length,
    failed: report.results.filter(item => item.result === 'FAIL').map(({ name, max_error_px }) => ({ name, max_error_px })),
    close_projection: report.close_projection, errors: report.errors, report: path.join(output, 'cloud-projection-report.json') }, null, 2));
  return report;
}
if (require.main === module) (async () => {
  const [destination, realFile, ...flags] = process.argv.slice(2);
  const temporary = destination ? null : await fs.mkdtemp(path.join(os.tmpdir(), 'photostudio-projection-'));
  try { const report = await main(destination || temporary, realFile, { fallbackOnly: flags.includes('--fallback-only') }); if (report.result !== 'PASS') process.exitCode = 1; }
  finally { if (temporary) await fs.rm(temporary, { recursive: true, force: true }); }
})().catch(error => { console.error(error); process.exitCode = 1; });
module.exports = { main };
