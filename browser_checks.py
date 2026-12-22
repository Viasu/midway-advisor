"""Run a real Chromium DOM smoke test with an isolated profile and offline server."""
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest import TestCase, main

import app


CHECK = """
<script>
(async()=>{
 const wait=async test=>{for(let i=0;i<100;i++){if(test())return;await new Promise(r=>setTimeout(r,100))}throw Error('等待超时')};
 const set=(id,value)=>{el(id).value=value;el(id).dispatchEvent(new Event('input',{bubbles:true}))};
 try{
  await wait(()=>el('name').textContent.includes('R0'));
  set('hero','sniper');set('room',6);set('gold',1900);set('free_slots',2);set('offers','Ballista=1800');
  await wait(()=>el('budget').textContent.includes('首选')&&el('shop').textContent.includes('Ballista'));
  if(!el('build').textContent.includes('目标：')||!el('team').textContent)throw Error('构筑或队伍未显示');
  set('stage','combat');await wait(()=>el('name').textContent.includes('R6')&&!el('budget').textContent);
  el('undo').click();await wait(()=>el('stage').value===''&&el('budget').textContent.includes('首选'));
  el('audit').click();await wait(()=>el('audit_result').textContent.includes('误扣款 0'));
  document.body.dataset.check='passed';
 }catch(e){document.body.dataset.check='failed';document.body.dataset.error=e.message}
})();
</script>
"""


class CheckHandler(app.Handler):
    def do_GET(self):
        if self.path == "/":
            page = (app.ROOT / "index.html").read_text(encoding="utf8")
            self.send(page.replace("</html>", CHECK + "</html>").encode(), "text/html")
        else:
            super().do_GET()


class BrowserChecks(TestCase):
    def test_offline_control_panel(self):
        candidates = [os.environ.get("MIDWAY_CHROMIUM"),
                      r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                      r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
        browser = next((path for path in candidates if path and Path(path).is_file()), None)
        if browser is None:
            self.skipTest("Chromium browser not found")
        with tempfile.TemporaryDirectory() as profile, app.ThreadingHTTPServer(("127.0.0.1", 0), CheckHandler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                result = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run",
                                         "--no-default-browser-check", "--no-proxy-server",
                                         f"--user-data-dir={profile}", "--virtual-time-budget=15000", "--dump-dom",
                                         f"http://127.0.0.1:{server.server_port}/"], capture_output=True, timeout=50)
                dom = result.stdout.decode("utf-8", errors="replace")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace")[-1500:])
                self.assertIn('data-check="passed"', dom, dom[dom.find("<body"):dom.find("<body") + 250])
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
