// Exercise a real starter model on the packaged desktop app or staged web app.
const { chromium, webkit, firefox } = require("playwright");
const assert = require("node:assert/strict");
const origin = process.argv[2];
const engine = {chromium,webkit,firefox}[process.argv[3] || "chromium"];
if (new URL(origin).hostname !== "127.0.0.1") throw Error("Run on a disposable local server.");
(async()=>{
  const browser = await engine.launch();
  const page = await browser.newPage({reducedMotion:"reduce"});
  const issues = [];
  let blockRequests = false;
  page.on("pageerror", e=> issues.push(e.message));
  page.on("console",m=>{if(m.type()==="error")console.log("console",m.text().slice(0,260));});
  page.on("response",r=>{if(r.status()>=400)console.log(r.url().slice(0,120),r.status());});
  await page.context().route("**/*", route=>{
    if (new URL(route.request().url()).origin === new URL(origin).origin) return blockRequests ? route.abort("internetdisconnected") : route.continue();
    issues.push("Unexpected external request");
    return route.abort();
  });
  page.setDefaultTimeout(12000);
  try{
    await page.goto(origin);
    if (await page.locator("#overview").count()) {
      await page.locator('.actions [href="#install"]').click();
      await page.locator("#starterButton").click();
      await page.waitForURL(/app\.html$/,{timeout:45000});
      await page.waitForSelector("#prompt");
      await page.waitForFunction(()=>document.getElementById("engineHint")?.textContent.includes("ready"));
    } else {
      await page.waitForSelector("#prompt");
      await page.waitForFunction(()=>navigator.serviceWorker.controller);
      await page.locator("#engineHint").filter({hasText:/included AI|starter AI/}).click();
      await page.waitForFunction(()=>!document.querySelector("#modal[open]"),null,{timeout:35000});
    }
    assert.match(await page.innerText("#engineHint"),/ready/i);
    console.log(engine.name(),"Starter model ready");
    // Gecko rejects reload before consulting its worker in emulated offline mode.
    // Also deny requests that escape the worker at the network boundary.
    blockRequests = engine === firefox;
    if (engine !== firefox) await page.context().setOffline(true);
    await page.reload();
    await page.waitForSelector("#prompt");
    await page.waitForFunction(()=>document.getElementById("engineHint")?.textContent.includes("ready"));
    await page.fill("#prompt","Name a fruit that grows on trees.");
    await page.locator(".send").click();
    await page.waitForSelector("article.reply:not(:has(#generating))",{timeout:100000});
    const reply = await page.innerText("article.reply");
    console.log("Offline answer",reply.slice(0,245));
    assert.match(reply,/Interpretation/);
    assert(!/unavailable|no AI answer|[Ff]ailed/.test(reply));
    assert.deepEqual(issues,[]);
  }catch(err){
    console.log("Failure",issues,(await page.innerText("body")).slice(-620));
    throw err;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
