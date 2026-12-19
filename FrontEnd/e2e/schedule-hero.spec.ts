import { expect, test, type Locator, type Page } from "@playwright/test";
import { expectRouteReady } from "./fixtures/routeReadiness";
import { getHeroThemes } from "../src/pages/employee-schedule/model/heroThemes";

test.use({ timezoneId: "Europe/Warsaw" });
async function mockScheduleHero(page: Page, language: string, themeId: string, columnSync?: (id: number) => number) {
  await page.route('**/api/**', async route => {
    const path=new URL(route.request().url()).pathname;
    if (!path.startsWith('/api/')) return route.continue();
    let body: unknown=[];
    if(path==='/api/auth/session') body={role:'employee',employeeId:12,userName:'oleg',displayName:'Oleh Protsun'};
    else if(path==='/api/account-language') body={language};
    else if(path==='/api/employee/schedule/hero-theme') body={themeId};
    else if (columnSync && path.startsWith("/api/employee-ui-state/schedule-columns/")) {
      const status = columnSync(Number(path.split("/").at(-1)));
      return route.fulfill(status === 404 ? { status, json: { title: "Not Found", status } } : { status });
    }
    else if(path==='/api/employee-ui-state') body={scheduleColumnOrders:{},readNotificationIds:[],pinnedSwapIds:[]};
    else if(path==='/api/employee-schedules') body=[{id:1,containerId:1,containerName:'Main',shopId:1,shopName:'Shop',name:'Front Desk',year:2026,month:9,publicationStatus:'public',employees:[{id:1,employeeId:12,firstName:'Oleh',lastName:'Protsun',displayName:'Oleh Protsun',displayOrder:0}],slots:[19,20].map(day=>({id:day,dayOfMonth:day,slotNo:1,employeeId:12,fromTime:'08:00',toTime:'16:00',status:'ASSIGNED'}))}];
    else if(path==='/api/employee-shift-corrections/history') body={items:[],nextBeforeId:null};
    else if(path.includes('negotiate')) return route.fulfill({status:503});
    await route.fulfill({contentType:'application/json',body:JSON.stringify(body)});
  });
}

const testNow = new Date("2026-09-19T10:00:00Z");
const reflectionLayers = "[data-hero-reflection]";

async function openHero(page: Page, language: string, { sensors = true, legacyDebug = false, themeId = "default", columnSync = undefined as ((id: number) => number) | undefined } = {}) {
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
  await mockScheduleHero(page, language, themeId, columnSync);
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

test("employee schedule ignores obsolete local column orders when opening", async ({ page }) => {

  const submitted: number[] = [];
  const key = "gf3:employee-schedule-column-order:v1:employee-12";
  await page.addInitScript(storageKey => localStorage.setItem(storageKey, JSON.stringify({
    version: 1, scheduleOrders: { "1": [12], "98765": [12] },
  })), key);
  const hero = await openHero(page, "en", { columnSync: id => {
    submitted.push(id);
    return 404; // Schedule 1 can become unavailable between reading the list and syncing.
  } });
  await expect(hero).toBeVisible();
  await expect.poll(() => submitted).toEqual([1]);
  await expect(page.getByText("Not Found", { exact: true })).toHaveCount(0);
  expect(await page.evaluate(key => JSON.parse(localStorage.getItem(key)!).scheduleOrders, key))
    .toMatchObject({ "1": [12], "98765": [12] });
});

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
      detachedBackground: getComputedStyle(document.documentElement, "::before").content,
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
    if (isMobile) expect(a.detachedBackground).toBe("none");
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

for (const name of ["Pearl nickel", "Night tide"]) {
  test("schedule frosted glass keeps content and palette usable with " + name, async ({ page, browserName }) => {
    if (browserName === "chromium") {
      const cdp = await page.context().newCDPSession(page);
      await cdp.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-transparency", value: "no-preference" }] });
    }
    const theme = getHeroThemes("en").find(item => item.name === name)!;
    const hero = await openHero(page, "en", { themeId: theme.id });
    await expect(hero).toHaveAttribute("data-hero-theme", theme.id);
    await letEntranceFinish(hero);
    const appearance = await hero.evaluate(element => {
      const palette = element.querySelector("[data-hero-theme-trigger]")!;
      const clock = palette.parentElement!.querySelector("time")!;
      const card = element.querySelector("h2")!.parentElement!.parentElement!;
      const dock = element.closest("[data-employee-content]")?.parentElement?.querySelector('nav[data-employee-nav][class*="_mobileTabs_"]');
      const filter = (css: CSSStyleDeclaration) => css.getPropertyValue("backdrop-filter") || css.getPropertyValue("-webkit-backdrop-filter");
      return { overflow: element.scrollWidth - element.clientWidth, dockFilter: dock ? filter(getComputedStyle(dock)) : null, materials: [
        getComputedStyle(palette), getComputedStyle(clock), getComputedStyle(card, "::before"),
      ].map(css => ({ tint: css.backgroundImage, blur: filter(css) })) };
    });
    expect(appearance.overflow).toBeLessThanOrEqual(1);
    for (const material of appearance.materials) {
      expect(material.tint).toContain("linear-gradient");
      expect(material.blur).toContain("blur(20px)");
      expect(material.blur).toContain("saturate(1.8)");
      if (appearance.dockFilter) expect(material.blur).toBe(appearance.dockFilter);
    }
    await hero.locator("[data-hero-theme-trigger]").click();
    await expect(page.getByRole("dialog", { name: "Schedule theme" })).toBeVisible();
  });
}

test("theme chooser keeps the real Hero above the scrollable choices on a small phone", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const hero = await openHero(page, "en");
  const trigger = hero.locator("[data-hero-theme-trigger]");
  const date = await hero.locator("time").first().innerText();
  const clock = await hero.locator("time").last().innerText();
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Schedule theme" });
  const preview = dialog.getByTestId("hero-theme-preview");
  await expect(preview).toBeVisible();
  for (const text of [date, clock, "Hey, Oleh", "Now", "Tomorrow", "F31", "09:00 - 15:00", "15:00 - 22:00"])
    await expect(preview).toContainText(text);
  await expect(preview.locator("button, a[href], input")).toHaveCount(0);
  await expect(preview).not.toContainText("Front Desk");
  await expect(dialog.getByRole("searchbox")).toHaveCount(0);
  await expect(dialog.getByRole("combobox")).toHaveCount(0);
  await expect(dialog.getByRole("radio")).toHaveCount(getHeroThemes('en').length);
  const apply = dialog.getByRole("button", { name: "Apply theme" });
  await expect(apply).toBeDisabled();
  await expect(apply).toBeInViewport();
  const firstTile = dialog.getByRole("radio").first();
  await expect(firstTile).toBeInViewport();
  const swatchScroll = dialog.locator("[data-hero-theme-scroll]");
  const fadeFrame = swatchScroll.locator("..");
  await expect(fadeFrame).not.toHaveAttribute("data-fade-top", "");
  await expect(fadeFrame).toHaveAttribute("data-fade-bottom", "");
  await swatchScroll.evaluate(el => { el.scrollTop = el.scrollHeight; });
  await expect(fadeFrame).toHaveAttribute("data-fade-top", "");
  await expect(fadeFrame).not.toHaveAttribute("data-fade-bottom", "");
  await swatchScroll.evaluate(el => { el.scrollTop = 0; });
  const previewBox = (await preview.boundingBox())!;
  const firstBox = (await firstTile.boundingBox())!;
  expect(previewBox.y + previewBox.height).toBeLessThanOrEqual(firstBox.y + 1);
  expect(await dialog.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  const choice = dialog.locator('input[type="radio"][value="112"]');
  await choice.check();
  await expect(preview).toHaveAttribute("data-theme-preview", "112");
  await expect(apply).toBeEnabled();
  await expect(apply).toBeInViewport();
  await expect(page.locator("main section[data-hero-theme]")).toHaveAttribute("data-hero-theme", "default");
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await expect(hero).toHaveAttribute("data-hero-theme", "default");
});

const colorMotion = "[data-hero-color-motion]";
async function forceCssColorFlow(page: Page) {
  await page.addInitScript(() => {
    const getContext = HTMLCanvasElement.prototype.getContext;
    Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
      configurable: true,
      value: function (this: HTMLCanvasElement, type: string, ...args: unknown[]) {
        return type.toLowerCase().includes("webgl") ? null : Reflect.apply(getContext, this, [type, ...args]);
      },
    });
  });
}
async function colorPhase(card: Locator, phase: number, elapsedMs?: number) {
  return card.evaluate(async (element, { phase, elapsedMs, colorMotion }) => {
    const layers = [...element.querySelectorAll(colorMotion)];
    await Promise.all(layers.map(async layer => {
      for (const animation of layer.getAnimations()) {
        animation.pause();
        await animation.ready;
        animation.currentTime = elapsedMs ?? Number(animation.effect!.getComputedTiming().duration) * phase;
      }
    }));
    return {
      paint: layers.map(layer => {
        const style = getComputedStyle(layer);
        return [style.transform, style.opacity, style.backgroundImage];
      }),
      chrome: [...element.querySelectorAll("h1, h2, time, strong, [data-hero-theme-trigger]")].map(node => {
        const { x, y, width, height } = node.getBoundingClientRect();
        return [x, y, width, height, getComputedStyle(node).transform];
      }),
    };
  }, { phase, elapsedMs, colorMotion });
}

async function visibleColorChange(card: Locator, first: Buffer, second: Buffer) {
  return card.evaluate(async (_element, frames) => {
    const loadFrame = async (frame: string) => {
      const image = new Image();
      image.src = "data:image/png;base64," + frame;
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      const paint = canvas.getContext("2d", { willReadFrequently: true })!;
      paint.drawImage(image, 0, 0);
      return paint.getImageData(0, 0, canvas.width, canvas.height).data;
    };
    const [a, b] = await Promise.all(frames.map(loadFrame));
    if (a.length !== b.length) throw Error("Hero dimensions changed with animation");
    let changed = 0;
    for (let i = 0; i < a.length; i += 4) {
      if (Math.max(Math.abs(a[i] - b[i]), Math.abs(a[i + 1] - b[i + 1]), Math.abs(a[i + 2] - b[i + 2])) >= 10) changed++;
    }
    return changed / (a.length / 4);
  }, [first.toString("base64"), second.toString("base64")]);
}

test("CSS fallback colors flow without shifting schedule controls, including picker preview", async ({ page }) => {
  await forceCssColorFlow(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const hero = await openHero(page, "en", { themeId: "074" });
  await expect(hero).toHaveAttribute("data-hero-theme", "074");
  await letEntranceFinish(hero);
  await expect(hero.locator(colorMotion)).toHaveCount(2);
  const start = await colorPhase(hero, 0);
  const a = await hero.screenshot({ scale: "css" });
  const middle = await colorPhase(hero, 0, 2_200);
  const b = await hero.screenshot({ scale: "css" });
  expect(middle.paint).not.toEqual(start.paint);
  expect(await visibleColorChange(hero, a, b), "Pearl nickel visibility after 2.2 s").toBeGreaterThanOrEqual(.05);
  expect(middle.chrome).toEqual(start.chrome);
  expect((await colorPhase(hero, 1)).paint).toEqual(start.paint);
  await hero.locator(colorMotion).evaluateAll(layers => layers.flatMap(layer => layer.getAnimations()).forEach(animation => animation.play()));

  const actual = page.locator("main section[data-hero-theme]");
  await hero.locator("[data-hero-theme-trigger]").click();
  const dialog = page.getByRole("dialog", { name: "Schedule theme" });
  const preview = dialog.getByTestId("hero-theme-preview");
  await dialog.locator('input[type="radio"][value="112"]').check();
  await expect(preview).toHaveAttribute("data-theme-preview", "112");
  await expect(actual).toHaveAttribute("data-hero-theme", "074");
  await expect.poll(() => actual.locator(colorMotion).evaluateAll(layers => layers.map(layer => getComputedStyle(layer).animationPlayState))).toEqual(["paused", "paused"]);
  await expect(preview.locator(colorMotion)).toHaveCount(2);
  await expect.poll(() => preview.locator(colorMotion).evaluateAll(layers => layers.map(layer => getComputedStyle(layer).animationPlayState))).toEqual(["running", "running"]);
  const previewStart = await colorPhase(preview, 0);
  const previewA = await preview.screenshot({ scale: "css" });
  expect((await colorPhase(preview, 0, 2_200)).paint).not.toEqual(previewStart.paint);
  const previewB = await preview.screenshot({ scale: "css" });
  expect(await visibleColorChange(preview, previewA, previewB), "Gilded obsidian preview visibility after 2.2 s").toBeGreaterThanOrEqual(.05);
  const swatches = dialog.locator('input[type="radio"] + span');
  expect(await swatches.evaluateAll(tiles => tiles.flatMap(tile => tile.getAnimations()).length)).toBe(0);

  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const card of [actual, preview]) {
    await expect.poll(() => card.locator(colorMotion).evaluateAll(layers => layers.flatMap(layer => layer.getAnimations()).length)).toBe(0);
  }
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(hero).toHaveAttribute("data-hero-theme", "074");
});

test("material themes have different CSS fallback finishes and respect reduced motion", async ({ page }) => {
  test.setTimeout(60_000);
  await forceCssColorFlow(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const hero = await openHero(page, "en", { themeId: "113" });
  await expect(hero).toHaveAttribute("data-hero-material", "glass");
  await expect(hero).toHaveAttribute("data-hero-artwork", "/hero-materials/glass-0.webp");
  await hero.locator("[data-hero-theme-trigger]").click();
  const actual = page.locator("main section[data-hero-theme]");
  await expect.poll(() => actual.locator(colorMotion).evaluateAll(layers => layers.map(layer => getComputedStyle(layer).animationPlayState))).toEqual(["paused", "paused"]);
  const dialog = page.getByRole("dialog", { name: "Schedule theme" });
  const preview = dialog.getByTestId("hero-theme-preview");
  const card = preview.locator("[data-hero-preview-card]");
  const finishes = [["113", "glass"], ["123", "lava"], ["133", "mercury"], ["143", "ink"], ["153", "gradient"]] as const;
  const recipes = new Set<string>();
  for (const [id, material] of finishes) {
    await dialog.locator('input[type="radio"][value="' + id + '"]').check();
    await expect(preview).toHaveAttribute("data-theme-preview", id);
    await expect(card).toHaveAttribute("data-hero-material", material);
    const source = "/hero-materials/" + material + "-0.webp";
    await expect(card).toHaveAttribute("data-hero-artwork", source);
    const dimensions = await page.evaluate(async url => {
      const image = new Image();
      image.src = url;
      await image.decode();
      return [image.naturalWidth, image.naturalHeight];
    }, source);
    expect(dimensions, material).toEqual([748, 496]);
    const recipe = await card.locator(colorMotion).evaluateAll(layers => layers.map(layer => {
      const style = getComputedStyle(layer);
      return { animation: style.animationName, paint: style.backgroundImage };
    }));
    expect(recipe, material).toHaveLength(2);
    expect(recipe[0].paint, material).toContain(source);
    expect(recipe.every(layer => layer.animation !== "none" && layer.paint !== "none"), material).toBe(true);
    recipes.add(recipe.map(layer => layer.animation).join("/"));
    const first = await colorPhase(card, 0, 0);
    const second = await colorPhase(card, 0, 2_200);
    expect(second.paint, material).not.toEqual(first.paint);
    expect(second.chrome, material).toEqual(first.chrome);
  }
  expect(recipes.size).toBe(5);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(() => card.locator(colorMotion).evaluateAll(layers => layers.flatMap(layer => layer.getAnimations()).length)).toBe(0);
  await expect(card).toHaveAttribute("data-hero-material", "gradient");
  await expect(card).toBeVisible();
  await expect(actual).toHaveAttribute("data-hero-theme", "113");
});

for (const theme of ["074", "133"]) {
  test("live fluid renderer redraws a fixed canvas for theme " + theme, async ({ page }) => {
    test.setTimeout(60_000);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ reducedMotion: "no-preference" });
    const hero = await openHero(page, "en", { themeId: theme });
    await expect(hero).toHaveAttribute("data-hero-theme", theme);
    await letEntranceFinish(hero);
    const canRunShader = await page.evaluate(() => {
      const gl = document.createElement("canvas").getContext("webgl");
      if (!gl) return false;
      gl.getExtension("WEBGL_lose_context")?.loseContext();
      return true;
    });
    const fluid = hero.locator("canvas[data-hero-fluid]");
    if (!canRunShader) {
      await expect(fluid).not.toHaveAttribute("data-hero-fluid-state", "ready");
      await expect(hero.locator(colorMotion)).toHaveCount(2);
      return;
    }
    await expect(fluid).toHaveAttribute("data-hero-fluid-state", "ready");
    const geometry = () => fluid.evaluate(canvas => {
      const { x, y, width, height } = canvas.getBoundingClientRect();
      return [x, y, width, height, getComputedStyle(canvas).transform];
    });
    const fixed = await geometry();
    const first = await fluid.screenshot({ scale: "css" });
    await expect.poll(async () => {
      const next = await fluid.screenshot({ scale: "css" });
      return await visibleColorChange(hero, first, next);
    }, { timeout: 7_000 }).toBeGreaterThan(.015);
    const after = await geometry();
    // Screenshot capture may round fractional scroll offset differently in WebKit.
    for (let i = 0; i < 4; i++) expect(Math.abs(Number(after[i]) - Number(fixed[i]))).toBeLessThan(.25);
    expect(fixed[4]).toBe("none");
    expect(after[4]).toBe("none");
    const trigger = hero.locator("[data-hero-theme-trigger]");
    await trigger.click();
    const dialog = page.getByRole("dialog", { name: "Schedule theme" });
    const preview = dialog.getByTestId("hero-theme-preview");
    await expect(preview.locator("canvas[data-hero-fluid]")).toHaveAttribute("data-hero-fluid-state", "ready");
    await expect(page.locator("main canvas[data-hero-fluid][data-hero-fluid-state=ready]")).toHaveCount(0);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await expect(preview.locator("canvas[data-hero-fluid][data-hero-fluid-state=ready]")).toHaveCount(0);
    await expect(preview).toBeVisible();
  });
}

type GestureEvent = "touchstart" | "touchmove" | "touchend" | "touchcancel";
async function finger(origin: Locator, type: GestureEvent, x: number, y: number) {
  return origin.evaluate((target, { type, x, y }) => {
    // Desktop WebKit's Touch constructor is not exposed with every Playwright port.
    const event = new Event(type, { bubbles: true, cancelable: true });
    const finger = { identifier: 1, clientX: x, clientY: y };
    Object.defineProperty(event, "touches", { value: type === "touchend" || type === "touchcancel" ? [] : [finger] });
    target.dispatchEvent(event);
    return event.defaultPrevented;
  }, { type, x, y });
}

function pullAppearance(hero: Locator) {
  return hero.evaluate(element => {
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    const material = element.querySelector<HTMLElement>("[data-hero-reflection=color]")?.parentElement;
    const root = document.documentElement;
    return {
      top: rect.top, width: rect.width, height: rect.height, corner: style.borderBottomLeftRadius,
      fill: style.getPropertyValue("--hero-artwork-plate").trim(),
      maskHeight: material?.getBoundingClientRect().height,
      transform: style.transform, scroll: window.scrollY, scrollHeight: root.scrollHeight,
      rootPhoto: getComputedStyle(root).backgroundImage + " " + getComputedStyle(root,"::before").backgroundImage,
      rootPicture: getComputedStyle(root,"::before").content,
      perHeroExtension: getComputedStyle(element,"::before").content,
    };
  });
}

test("mobile schedule elastically stretches its own rounded hero, without a detached image @mobile-only", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  const hero = await openHero(page, "en", { themeId: "123" });
  await letEntranceFinish(hero);
  const title = hero.getByRole("heading", { level: 1 });
  const nativeOverscroll = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("overscroll-behavior-y"));
  expect(["", "auto"]).toContain(nativeOverscroll);
  const base = await pullAppearance(hero);
  expect(base.fill).toContain("/hero-materials/lava-0.webp");
  expect(base.rootPhoto).not.toContain("/hero-materials/");
  expect(base.rootPicture).toBe("none");
  expect(base.perHeroExtension).toBe("none");

  expect(await finger(title, "touchstart", 120, 45)).toBe(false);
  expect(await finger(title, "touchmove", 120, 48)).toBe(false); // Too small to claim a possible tap.
  expect(await finger(title, "touchmove", 124, 115)).toBe(true);
  await expect(hero).toHaveAttribute("data-hero-pull", "dragging");
  await expect.poll(async () => (await pullAppearance(hero)).height - base.height).toBeGreaterThan(22);
  expect(await finger(title, "touchmove", 126, 330)).toBe(true);
  await expect.poll(async () => (await pullAppearance(hero)).height - base.height).toBeGreaterThan(76);
  const stretched = await pullAppearance(hero);
  expect(stretched.height - base.height).toBeLessThanOrEqual(112);
  expect(stretched.scrollHeight).toBeGreaterThan(base.scrollHeight);
  expect(stretched.top).toBeCloseTo(base.top, 0);
  expect(stretched.width).toBeCloseTo(base.width, 0);
  expect(stretched.corner).toBe(base.corner);
  expect(stretched.transform).toBe("none");
  expect(stretched.scroll).toBe(0);
  expect(stretched.fill).toBe(base.fill);
  expect(stretched.maskHeight).toBeCloseTo(stretched.height, 0);
  expect(stretched.rootPhoto).not.toContain("/hero-materials/");
  expect(stretched.rootPicture).toBe("none");

  await finger(title, "touchend", 126, 330);
  await expect(hero).toHaveAttribute("data-hero-pull", "releasing");
  await expect(hero).not.toHaveAttribute("data-hero-pull", /./);
  await expect.poll(async () => (await pullAppearance(hero)).height).toBeCloseTo(base.height, 0);
});

test("mobile schedule leaves horizontal drags, arrival at the top, and palette alone @mobile-only", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const hero = await openHero(page, "en", { themeId: "123" });
  const title = hero.getByRole("heading", { level: 1 });
  const trigger = hero.locator("[data-hero-theme-trigger]");

  await finger(title, "touchstart", 110, 75);
  expect(await finger(title, "touchmove", 210, 78)).toBe(false);
  await finger(title, "touchend", 210, 78);
  await expect(hero).not.toHaveAttribute("data-hero-pull", /./);

  await finger(title, "touchstart", 110, 75);
  expect(await finger(title, "touchmove", 110, 50)).toBe(false);
  await finger(title, "touchend", 110, 50);

  await page.evaluate(() => window.scrollTo(0, 400));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(40);
  await finger(title, "touchstart", 110, 75);
  expect(await finger(title, "touchmove", 113, 190)).toBe(false);
  await page.evaluate(() => window.scrollTo(0, 0));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
  expect(await finger(title, "touchmove", 113, 245)).toBe(false);
  await finger(title, "touchend", 113, 245);
  await expect(hero).not.toHaveAttribute("data-hero-pull", /./);

  const immediateAfterScroll = await title.evaluate(target => {
    window.dispatchEvent(new Event("scroll"));
    return (["touchstart", "touchmove", "touchend"] as const).map((type, i) => {
      const event = new Event(type, { bubbles: true, cancelable: true });
      Object.defineProperty(event, "touches", { value: i === 2 ? [] : [{ identifier: 1, clientX: 120, clientY: 75 + i * 120 }] });
      return !target.dispatchEvent(event);
    });
  });
  expect(immediateAfterScroll).toEqual([false, false, false]);
  await page.waitForTimeout(150); // The next contact is a separate gesture after the top settles.
  const schedule = page.getByText("Schedules", { exact: true });
  await finger(schedule, "touchstart", 125, 320);
  expect(await finger(schedule, "touchmove", 125, 440)).toBe(false);
  await finger(schedule, "touchend", 125, 440);
  await expect(hero).not.toHaveAttribute("data-hero-pull", /./);

  await finger(trigger, "touchstart", 240, 40);
  expect(await finger(trigger, "touchmove", 240, 160)).toBe(false);
  await finger(trigger, "touchend", 240, 160);
  await trigger.click();
  const palette = page.getByRole("dialog", { name: "Schedule theme" });
  await expect(palette).toBeVisible();
  await finger(palette, "touchstart", 120, 75);
  expect(await finger(palette, "touchmove", 120, 190)).toBe(false);
  await finger(palette, "touchcancel", 120, 190);
  await expect(hero).not.toHaveAttribute("data-hero-pull", /./);
  await palette.getByRole("button", { name: "Close", exact: true }).click();

  await finger(title, "touchstart", 80, 52);
  expect(await finger(title, "touchmove", 80, 188)).toBe(true);
  await expect(hero).toHaveAttribute("data-hero-pull", "dragging");
  await finger(title, "touchcancel", 80, 188);
  await expect(hero).not.toHaveAttribute("data-hero-pull", /./);
});

test("Chromium real touch reaches top natively, then permits a separate gradual Hero pull @mobile-only @chromium-touch", async ({ page, context }) => {

  await page.setViewportSize({ width: 375, height: 812 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const hero = await openHero(page, "en", { themeId: "123" });
  const base = await pullAppearance(hero);
  const cdp = await context.newCDPSession(page);
  try {
    await page.evaluate(() => window.scrollTo(0, 170));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(80);
    const x = 130, y = 55;
    await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{x, y}] });
    for (const step of [1, 5, 12, 27, 55, 96, 142, 194, 242, 325]) {
      await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{x, y: y + step}] });
      await expect(hero).not.toHaveAttribute("data-hero-pull", /./);
    }
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    // Continue the very same finger press after reaching top. The native gesture must never turn into the Hero effect.
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{x, y: 430}] });
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{x, y: 485}] });
    await expect(hero).not.toHaveAttribute("data-hero-pull", /./);
    expect((await pullAppearance(hero)).height).toBeCloseTo(base.height, 0);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await page.waitForTimeout(170); // Separate deliberate pull after the native scroll has settled.

    await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{x, y}] });
    for (const step of [1, 3, 5, 9, 15, 28, 51, 84, 150]) {
      await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{x, y: y + step}] });
    }
    await expect(hero).toHaveAttribute("data-hero-pull", "dragging");
    await expect.poll(async () => (await pullAppearance(hero)).height - base.height).toBeGreaterThan(48);
    expect(await page.evaluate(() => window.scrollY)).toBe(0);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await expect(hero).not.toHaveAttribute("data-hero-pull", /./);
    await expect.poll(async () => (await pullAppearance(hero)).height).toBeCloseTo(base.height, 0);
  } finally {
    await cdp.detach();
  }
});
