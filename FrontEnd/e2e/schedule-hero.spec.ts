import { expect, test, type Locator, type Page } from "@playwright/test";
import { expectRouteReady } from "./fixtures/routeReadiness";

test.use({ timezoneId: "Europe/Warsaw" });
async function mockScheduleHero(page: Page, language: string) {
  await page.route('**/api/**', async route => {
    const path=new URL(route.request().url()).pathname;
    if (!path.startsWith('/api/')) return route.continue();
    let body: unknown=[];
    if(path==='/api/auth/session') body={role:'employee',employeeId:12,userName:'oleg',displayName:'Oleh Protsun'};
    else if(path==='/api/account-language') body={language};
    else if(path==='/api/employee/schedule/hero-theme') body={themeId:'default'};
    else if(path==='/api/employee-ui-state') body={scheduleColumnOrders:{},readNotificationIds:[],pinnedSwapIds:[]};
    else if(path==='/api/employee-schedules') body=[{id:1,containerId:1,containerName:'Main',shopId:1,shopName:'Shop',name:'Front Desk',year:2026,month:9,publicationStatus:'public',employees:[{id:1,employeeId:12,firstName:'Oleh',lastName:'Protsun',displayName:'Oleh Protsun',displayOrder:0}],slots:[19,20].map(day=>({id:day,dayOfMonth:day,slotNo:1,employeeId:12,fromTime:'08:00',toTime:'16:00',status:'ASSIGNED'}))}];
    else if(path==='/api/employee-shift-corrections/history') body={items:[],nextBeforeId:null};
    else if(path.includes('negotiate')) return route.fulfill({status:503});
    await route.fulfill({contentType:'application/json',body:JSON.stringify(body)});
  });
}

const testNow = new Date("2026-09-19T10:00:00Z");
const reflectionLayers = "[data-hero-reflection]";

async function openHero(page: Page, language: string, { sensors = true, legacyDebug = false } = {}) {
  await page.clock.setFixedTime(testNow);
  await page.addInitScript(hasSensors => {
    localStorage.setItem("gf3.auth.access-token", "hero-test");
    sessionStorage.setItem("gf3.pwa.install.dismissed", "1");
    const sensorProbes: string[] = [];
    Object.defineProperty(window, "__scheduleSensorProbes", { value: sensorProbes });
    for (const name of ["DeviceOrientationEvent", "DeviceMotionEvent"]) {
      const probe = class extends Event {
        static async requestPermission() {
          sensorProbes.push(name + ".requestPermission");
          return "denied";
        }
      };
      Object.defineProperty(window, name, {
        configurable: true,
        get() {
          sensorProbes.push(name);
          return hasSensors ? probe : undefined;
        },
      });
    }
    const names = new Set(["deviceorientation", "deviceorientationabsolute", "devicemotion"]);
    const register = EventTarget.prototype.addEventListener;
    EventTarget.prototype.addEventListener = function (type, listener, options) {
      if (names.has(type)) sensorProbes.push(type);
      return register.call(this, type, listener, options);
    };
  }, sensors);
  await mockScheduleHero(page, language);
  await page.goto(legacyDebug ? "/schedule?heroDebug=1" : "/schedule");
  const hero = page.getByRole("region", { name: language === "en" ? "Your upcoming shifts" : "Twoje najbliższe zmiany" });
  await expectRouteReady(hero, "/schedule");
  await expect(hero.getByRole("heading", { level: 1 })).toHaveText(language === "en" ? "Hey, Oleh" : "Cześć, Oleh");
  return hero;
}

async function expectNoSensors(page: Page) {
  const calls = await page.evaluate(() => (window as Window & { __scheduleSensorProbes: string[] }).__scheduleSensorProbes);
  expect(calls).toEqual([]);
  await expect(page.getByRole("button", { name: "Enable tilt reflections" })).toHaveCount(0);
  await expect(page.getByRole("complementary", { name: "Hero orientation diagnostics" })).toHaveCount(0);
}

async function letEntranceFinish(hero: Locator) {
  await hero.evaluate(async element => {
    await document.fonts.ready;
    const animations = element.getAnimations({ subtree: true });
    for (let parent = element.parentElement; parent; parent = parent.parentElement) animations.push(...parent.getAnimations());
    await Promise.all(animations.filter(a => a.playState === "running" && Number.isFinite(a.effect?.getComputedTiming().endTime))
      .map(animation => animation.finished.catch(() => {})));
  });
}

function reflectionAppearance(hero: Locator) {
  return hero.evaluate((element, selector) => {
    const css = getComputedStyle(element);
    const [color, sheen] = [...element.querySelectorAll<HTMLElement>(selector)];
    const material = color.parentElement!;
    const clip = material.getBoundingClientRect();
    const settings = getComputedStyle(material);
    const layers = [color, sheen].map(layer => {
      const style = getComputedStyle(layer);
      const rect = layer.getBoundingClientRect();
      const matrix = new DOMMatrixReadOnly(style.transform === "none" ? undefined : style.transform);
      return {
        x: matrix.m41, y: matrix.m42,
        rotation: [matrix.a, matrix.b, matrix.c, matrix.d],
        covers: rect.left <= clip.left && rect.right >= clip.right && rect.top <= clip.top && rect.bottom >= clip.bottom,
        background: style.backgroundImage, opacity: Number(style.opacity),
      };
    });
    const details = [element, ...element.querySelectorAll("h1, h2, time, strong")].map(node => {
      const { x, y, width, height } = node.getBoundingClientRect();
      return { x, y, width, height, transform: getComputedStyle(node).transform };
    });
    return {
      layers, details, overflow: element.scrollWidth - element.clientWidth,
      borderRadius: css.borderBottomLeftRadius, shadow: css.boxShadow, background: css.backgroundImage,
      cutout: settings.overflow, hitTest: settings.pointerEvents,
      sky: [getComputedStyle(element, "::before").backgroundImage, getComputedStyle(document.documentElement).getPropertyValue("--schedule-hero-background").trim()],
    };
  }, reflectionLayers);
}

function expectPalette(appearance: Awaited<ReturnType<typeof reflectionAppearance>>) {
  expect(appearance.hitTest).toBe("none");
  expect(appearance.cutout).toBe("hidden");
  expect(appearance.overflow).toBeLessThanOrEqual(1);
  expect(parseFloat(appearance.borderRadius)).toBeGreaterThanOrEqual(24);
  expect(appearance.shadow).not.toBe("none");
  expect(appearance.background).toContain("linear-gradient");
  expect(appearance.layers[0].background).toContain("radial-gradient");
  expect(appearance.layers[1].background).toContain("linear-gradient");
  expect(appearance.layers.map(layer => layer.opacity)).toEqual([0.53, 0.52]);
  expect(appearance.layers.every(layer => layer.covers)).toBe(true);
  expect(appearance.details.every(content => content.transform === "none")).toBe(true);
}

for (const language of ["en", "pl"]) {
  test("schedule greeting and shifts in " + language, async ({ page }) => {
    const hero = await openHero(page, language);
    await expect(hero.getByText(language === "en" ? "Ends in 4h 0m" : "Koniec za 4 godz. 0 min")).toBeVisible();
    await expect(hero.getByText(language === "en" ? "Starts in 20h 0m" : "Początek za 20 godz. 0 min")).toBeVisible();
    await expect(page.getByRole("button", { name: "Clock in" })).toHaveCount(0);
    for (const width of [320, 390, 768]) {
      await page.setViewportSize({ width, height: 844 });
      await letEntranceFinish(hero);
      expect(await hero.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      const headings = hero.getByRole("heading", { level: 2 });
      await expect(headings).toHaveCount(2);
      const difference = await headings.evaluateAll(elements =>
        Math.abs(elements[0].getBoundingClientRect().y - elements[1].getBoundingClientRect().y));
      expect(difference).toBeLessThan(2);
    }
    await page.clock.setFixedTime(new Date(testNow.getTime() + 60_000));
    await expect(hero.getByText(language === "en" ? "Ends in 3h 59m" : "Koniec za 3 godz. 59 min")).toBeVisible();
    await page.clock.setFixedTime(new Date(testNow.getTime() + 24 * 60 * 60 * 1000));
    await expect(hero.getByText(language === "en" ? "Day off" : "Dzień wolny")).toBeVisible();

    const scheduleSelector = page.getByRole("button", {
      name: language === "en" ? "Select schedule. Current schedule: Front Desk" : "Wybierz grafik. Aktualny grafik: Front Desk",
    });
    await scheduleSelector.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);

    await page.getByRole("link", { name: language === "en" ? "Profile" : "Profil", exact: true }).click();
    await expect(page).toHaveURL(/\/profile$/);
    await expect(hero).toHaveCount(0);
    await expectNoSensors(page);
  });
}

for (const sensors of [true, false]) {
  test("schedule reflections orbit without sensors " + (sensors ? "with device APIs exposed" : "with no device APIs"), async ({ page, isMobile }, testInfo) => {
    await page.setViewportSize({ width: isMobile ? 375 : 1440, height: 844 });
    await page.emulateMedia({ reducedMotion: "no-preference" });
    const hero = await openHero(page, "en", { sensors, legacyDebug: true });
    await letEntranceFinish(hero);
    const material = hero.locator(reflectionLayers);
    await expect(material).toHaveCount(2);

    const initialPose = await reflectionAppearance(hero);
    expectPalette(initialPose);
    // Geometry changes in the real running animation, without seeking, sensor events or permission.
    await expect.poll(async () => {
      const running = await reflectionAppearance(hero);
      return Math.hypot(running.layers[0].x - initialPose.layers[0].x, running.layers[0].y - initialPose.layers[0].y);
    }).toBeGreaterThan(1);
    expect((await reflectionAppearance(hero)).details).toEqual(initialPose.details);
    await expectNoSensors(page);

    const specs = await material.evaluateAll(elements => elements.map(layer => {
      const [orbit] = layer.getAnimations();
      return { running: orbit.playState, duration: orbit.effect!.getTiming().duration, loops: orbit.effect!.getTiming().iterations };
    }));
    expect(specs).toEqual(Array(2).fill({ running: "running", duration: 26_000, loops: Infinity }));
    const duration = Number(specs[0].duration);
    await material.evaluateAll(async elements => {
      await Promise.all(elements.map(async layer => {
        const [orbit] = layer.getAnimations();
        orbit.pause();
        await orbit.ready;
      }));
    });
    const seek = async (ms: number) => {
      await material.evaluateAll(async (elements, time) => {
        for (const layer of elements) layer.getAnimations()[0].currentTime = time;
        await new Promise(resolve => requestAnimationFrame(resolve));
      }, ms);
      return reflectionAppearance(hero);
    };
    const a = await seek(0);
    const firstCapture = sensors
      ? await hero.screenshot({ path: testInfo.outputPath("hero-reflection-phase-a.png") })
      : null;
    const b = await seek(duration / 4);
    const c = await seek(duration / 2);
    if (firstCapture) {
      const oppositeCapture = await hero.screenshot({ path: testInfo.outputPath("hero-reflection-phase-c.png") });
      expect(oppositeCapture.equals(firstCapture)).toBe(false);
    }
    const d = await seek(duration * .75);
    const lap = await seek(duration);
    const previous = await seek(duration - 30);
    const next = await seek(duration + 30);
    expect([a, b, c, d, lap, previous, next].every(pose => pose.layers.every(layer => layer.covers))).toBe(true);
    for (let i = 0; i < 2; i++) {
      const [east, south, west, north, end] = [a, b, c, d, lap].map(pose => pose.layers[i]);
      const radius = Math.abs(east.x);
      expect(radius).toBeGreaterThan(20);
      expect(Math.abs(east.y)).toBeLessThan(.1);
      expect(Math.abs(south.x)).toBeLessThan(.1);
      expect(south.y).toBeCloseTo(east.x, 1);
      expect(west.x).toBeCloseTo(-east.x, 1);
      expect(north.y).toBeCloseTo(-south.y, 1);
      expect(end).toEqual(east);
      expect([south, west, north].map(layer => layer.rotation)).toEqual(Array(3).fill(east.rotation));
      // The seam has the same tiny movement step as adjacent frames, not a jump.
      expect(Math.hypot(previous.layers[i].x - next.layers[i].x, previous.layers[i].y - next.layers[i].y)).toBeLessThan(1.2);
    }
    expect([a, b, c, d, lap].map(phase => phase.details)).toEqual(Array(5).fill(initialPose.details));
    expect(c.layers.map(layer => layer.background)).toEqual(a.layers.map(layer => layer.background));
    if (isMobile) {
      expect(a.sky[0]).not.toBe("none");
      expect(a.sky[0]).toBe(a.sky[1]);
    }
    await expectNoSensors(page);
  });
}

test("reduced motion keeps the schedule hero in its original static colors", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const hero = await openHero(page, "en", { legacyDebug: true });
  await letEntranceFinish(hero);
  const still = await reflectionAppearance(hero);
  expectPalette(still);
  expect(still.layers.map(({ x, y }) => [x, y])).toEqual([[0, 0], [0, 0]]);
  expect(await hero.locator(reflectionLayers).evaluateAll(layers => layers.flatMap(layer => layer.getAnimations()).length)).toBe(0);
  await page.evaluate(() => {
    window.dispatchEvent(Object.assign(new Event("deviceorientation"), { beta: 48, gamma: -26 }));
    window.dispatchEvent(new Event("devicemotion"));
  });
  expect(await reflectionAppearance(hero)).toEqual(still);
  await expectNoSensors(page);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect.poll(() => hero.locator(reflectionLayers).evaluateAll(layers => layers.flatMap(layer => layer.getAnimations()).length)).toBe(2);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(() => hero.locator(reflectionLayers).evaluateAll(layers => layers.flatMap(layer => layer.getAnimations()).length)).toBe(0);
  expect(await reflectionAppearance(hero)).toEqual(still);
  await expectNoSensors(page);
});

test("small schedule text stays readable through reflection peaks and in reduced motion", { tag: "@mobile-only" }, async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const hero = await openHero(page, "en");
  await letEntranceFinish(hero);
  const labels = await hero.evaluate(element => {
    const bounds = element.getBoundingClientRect();
    const nodes = [...element.querySelectorAll("time, h1, h2, strong, [class*='_range_'], [class*='_countdown_']")];
    return nodes.flatMap(node => {
      const selection = document.createRange();
      selection.selectNodeContents(node);
      const color = getComputedStyle(node).color.match(/\d+/g)!.slice(0, 3).map(Number);
      return [...selection.getClientRects()].filter(rect => rect.width > 4 && rect.height > 4).map(rect => ({
        name: node.textContent!,
        x: rect.x - bounds.x, y: rect.y - bounds.y, w: rect.width, h: rect.height,
        color, minimum: node.matches("h1") ? 3 : 4.5,
      }));
    });
  });
  const checkFrame = async (label: string) => {
    // Capture the paint underneath the entire text run, not the antialiased glyph color.
    const png = await hero.screenshot({ scale: "css", style:
      "section:has([data-hero-reflection]) * { color: transparent !important; text-shadow: none !important; }" });
    const violations = await page.evaluate(async ({ png, labels }) => {
      const image = new Image();
      image.src = "data:image/png;base64," + png;
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      const paint = canvas.getContext("2d", { willReadFrequently: true })!;
      paint.drawImage(image, 0, 0);
      const { data } = paint.getImageData(0, 0, canvas.width, canvas.height);
      const linear = (channel: number) => {
        const s = channel / 255;
        return s <= .04045 ? s / 12.92 : ((s + .055) / 1.055) ** 2.4;
      };
      const luminance = (r: number, g: number, b: number) => .2126 * linear(r) + .7152 * linear(g) + .0722 * linear(b);
      return labels.flatMap(({ name, color, x, y, w, h, minimum }) => {
        const foreground = luminance(color[0], color[1], color[2]);
        let contrast = Infinity;
        for (let row = Math.ceil(y + 1); row < Math.floor(y + h - 1); row++) {
          for (let col = Math.ceil(x + 1); col < Math.floor(x + w - 1); col++) {
            const at = (row * canvas.width + col) * 4;
            const backdrop = luminance(data[at], data[at + 1], data[at + 2]);
            contrast = Math.min(contrast, (Math.max(foreground, backdrop) + .05) / (Math.min(foreground, backdrop) + .05));
          }
        }
        return contrast >= minimum && Number.isFinite(contrast) ? [] : [{ name, contrast, minimum }];
      });
    }, { png: png.toString("base64"), labels });
    expect(violations, label).toEqual([]);
  };
  await hero.locator(reflectionLayers).evaluateAll(async layers => {
    for (const layer of layers) {
      const [animation] = layer.getAnimations();
      animation.pause();
      await animation.ready;
    }
  });
  for (const phase of [0, 3_250, 9_750, 19_500, 22_750]) {
    await hero.locator(reflectionLayers).evaluateAll(async (layers, milliseconds) => {
      for (const layer of layers) layer.getAnimations()[0].currentTime = milliseconds;
      await new Promise(resolve => requestAnimationFrame(resolve));
    }, phase);
    await checkFrame(String(phase) + "ms");
  }
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(() => hero.locator(reflectionLayers).evaluateAll(layers => layers.flatMap(layer => layer.getAnimations()).length)).toBe(0);
  await checkFrame("Reduced Motion");
});
