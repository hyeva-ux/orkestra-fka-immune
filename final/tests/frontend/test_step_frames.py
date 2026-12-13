"""Exercise local thumbnails with synthetic browser recordings. No files or providers."""
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
SCRIPT = Path(__file__).resolve().parents[2] / "frontend/assets/step-frames.js"


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch()
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Install Playwright Chromium to exercise local frame extraction")
            raise
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    tab = browser.new_page(service_workers="block")
    requests, errors = [], []
    tab.on("pageerror", lambda _: errors.append("page error"))
    tab.route("**/*", lambda route: (requests.append("network request"), route.abort()))
    tab.add_script_tag(path=SCRIPT)
    tab.evaluate("""() => {
      window.capture = window.OrkestraStepFrames.capture;
      window.inputURLs = new Set();
      window.created = 0;
      window.decoders = [];
      const create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
      URL.createObjectURL = blob => {
        const url = create(blob);
        inputURLs.add(url);
        created++;
        return url;
      };
      URL.revokeObjectURL = url => { inputURLs.delete(url); revoke(url); };
      const element = document.createElement.bind(document);
      document.createElement = name => {
        const node = element(name);
        if (name === "video") decoders.push(node);
        return node;
      };
      window.recordClip = async chunked => {
        const canvas = document.createElement("canvas"), ctx = canvas.getContext("2d");
        canvas.width=800; canvas.height=450;
        const stream=canvas.captureStream(20);
        const recorder=new MediaRecorder(stream, {mimeType:"video/webm;codecs=vp8"});
        const chunks=[];
        recorder.ondataavailable=e=>chunks.push(e.data);
        const stopped=new Promise(resolve=>recorder.onstop=resolve);
        if (chunked) recorder.start(100); else recorder.start();
        async function colour(value) {
          ctx.fillStyle=value;
          for (let i=0;i<12;i++){
            ctx.fillRect(0,0,800,450);
            await new Promise(resolve=>setTimeout(resolve,50));
          }
        }
        await colour("red");
        await colour("blue");
        recorder.stop();
        await stopped;
        stream.getTracks().forEach(t=>t.stop());
        return new Blob(chunks,{type:recorder.mimeType});
      };
      window.inspect = async image => {
        if (!image) return null;
        const bitmap = await createImageBitmap(image);
        const c = element("canvas").getContext("2d");
        c.drawImage(bitmap, 0, 0);
        const [r,g,b] = c.getImageData(20,20,1,1).data;
        const result = [image.type, bitmap.width, bitmap.height, r>b ? "red" : "blue"];
        bitmap.close();
        return result;
      };
    }""")
    yield tab
    tab.wait_for_function("!inputURLs.size && decoders.every(v => !v.hasAttribute('src'))", timeout=2500)
    tab.close()
    assert not requests
    assert not errors


def test_recorded_webm_uses_one_decoder_for_multiple_exact_offsets(page):
    results = page.evaluate("""async () => {
      const blob=await recordClip(true);
      const probe=new Audio();
      const loaded=new Promise((resolve,reject)=>{
        probe.onloadedmetadata=resolve;
        probe.onerror=()=>reject(Error("Cannot probe test clip"));
      });
      probe.src=URL.createObjectURL(blob);
      await loaded;
      const missing=!Number.isFinite(probe.duration);
      URL.revokeObjectURL(probe.src);
      probe.removeAttribute("src");
      probe.load();
      const before=created;
      const images=await Promise.all([850,0,100,1e7,850].map(ms=>capture(blob,ms)));
      images.push(await capture(blob,200));
      return [missing, created-before, await Promise.all(images.map(inspect))];
    }""")
    missing, created, images = results
    assert missing, results
    assert created == 1
    red = ["image/jpeg", 480, 270, "red"]
    blue = ["image/jpeg", 480, 270, "blue"]
    assert images == [blue, red, red, None, blue, red]


def test_invalid_or_cancelled_inputs_and_decode_error(page):
    assert page.evaluate("""async () => {
      const video=new Blob(["invalid"], {type:"video/webm"});
      const cancelled=new AbortController();
      cancelled.abort();
      const invalid=await Promise.all([
        ...[undefined,null,-1,NaN,Infinity,"1",true,{}].map(t=>capture(video,t)),
        capture(new Blob(),0),capture(null,0),capture("not a blob",0),
        capture(video,0,{signal:cancelled.signal})
      ]);
      const before=created;
      const active=new AbortController(), queued=new AbortController();
      const a=capture(video,0,{signal:active.signal});
      const b=capture(video,50,{signal:queued.signal});
      queued.abort(); active.abort();
      return [before, invalid.every(x=>x===null), await a, await b, await capture(video,0)];
    }""") == [0, True, None, None, None]

def test_aborting_during_encoding_drops_stale_callback_and_keeps_next_file_frame(page):
    result = page.evaluate("""async () => {
      const blob=await recordClip(false);
      const file=new File([blob],"fixture.webm",{type:blob.type});
      const controller=new AbortController();
      const encoder=HTMLCanvasElement.prototype.toBlob;
      let encoded;
      const blocked=new Promise(resolve=>{ encoded=resolve; });
      HTMLCanvasElement.prototype.toBlob=function(callback,...args){
        HTMLCanvasElement.prototype.toBlob=encoder;
        encoder.call(this, image=>encoded(()=>callback(image)), ...args);
      };
      const first=capture(file,100,{signal:controller.signal});
      const next=capture(file,850);
      // Fail promptly if the first capture ends before the encoder is reached.
      const deliver=await Promise.race([blocked,first]);
      if(typeof deliver!=="function")return false;
      controller.abort();
      const stale=await first;
      const current=await next;
      deliver();
      return [stale===null, await inspect(current), created];
    }""")
    assert result == [True, ["image/jpeg", 480, 270, "blue"], 2]
