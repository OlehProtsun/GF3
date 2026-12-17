import { expect, test as base, type Page } from '@playwright/test';
import { expectRouteReady } from './fixtures/routeReadiness';
import pl from '../src/shared/i18n/pl.json' with { type: 'json' };
const test = base.extend({
  channel: async ({ browserName }, provideChannel) => {
    await provideChannel(browserName === "chromium" ? "chromium" : undefined);
  },
});
test.use({ timezoneId: 'Europe/Warsaw' });
async function mockScheduleHero(page: Page, language: string) {
  await page.route('**/api/**', async route => {
    const path=new URL(route.request().url()).pathname;
    if (!path.startsWith('/api/')) return route.continue();
    let body: unknown=[];
    if(path==='/api/auth/session') body={role:'employee',employeeId:12,userName:'oleg',displayName:'Oleh Protsun'};
    else if(path==='/api/account-language') body={language};
    else if(path==='/api/employee-ui-state') body={scheduleColumnOrders:{},readNotificationIds:[],pinnedSwapIds:[]};
    else if(path==='/api/employee-schedules') body=[{id:1,containerId:1,containerName:'Main',shopId:1,shopName:'Shop',name:'Front Desk',year:2026,month:9,publicationStatus:'public',employees:[{id:1,employeeId:12,firstName:'Oleh',lastName:'Protsun',displayName:'Oleh Protsun',displayOrder:0}],slots:[19,20].map(day=>({id:day,dayOfMonth:day,slotNo:1,employeeId:12,fromTime:'08:00',toTime:'16:00',status:'ASSIGNED'}))}];
    else if(path==='/api/employee-shift-corrections/history') body={items:[],nextBeforeId:null};
    else if(path.includes('negotiate')) return route.fulfill({status:503});
    await route.fulfill({contentType:'application/json',body:JSON.stringify(body)});
  });
}

for (const language of ['en','pl']) {
 test('schedule greeting and shifts in ' + language, async ({ page, context, browserName, baseURL }) => {
  const native = browserName === "chromium" && language === "en";
  // Keep the native CDP sensor path even on Chromium versions that now require user activation.
  // Browser-test permissions are scoped to this loopback origin, never set in the app.
  if (native) {
    const origin = new URL(baseURL!).origin;
    await context.grantPermissions(["accelerometer", "gyroscope"], { origin });
  }
  await page.clock.install({time: new Date('2026-09-19T10:00:00Z')});
  await page.addInitScript(({ permissionRequired, native }) => {
    localStorage.setItem('gf3.auth.access-token', 'hero-test');
    sessionStorage.setItem('gf3.pwa.install.dismissed', '1');
    const add = window.addEventListener.bind(window);
    const remove = window.removeEventListener.bind(window);
    window.addEventListener = (type: string, listener: EventListenerOrEventListenerObject, options?: boolean | AddEventListenerOptions) => {
      add(type, listener, options);
      if (type === 'deviceorientation') document.documentElement.dataset.heroSensorReady = 'true';
    };
    window.removeEventListener = (type: string, listener: EventListenerOrEventListenerObject, options?: boolean | EventListenerOptions) => {
      remove(type, listener, options);
      if (type === 'deviceorientation') delete document.documentElement.dataset.heroSensorReady;
    };
    if (native) {
      window.ondeviceorientation = ({ alpha, beta, gamma }) => {
        document.documentElement.dataset.lastHeroOrientation = JSON.stringify([alpha, beta, gamma].map(angle => angle === null ? null : Math.round(angle * 10) / 10));
      };
      return;
    }
    class MockOrientation extends Event {}
    window.DeviceOrientationEvent = Object.assign(
      MockOrientation,
      permissionRequired ? { requestPermission: async () => 'granted' } : {},
    ) as unknown as typeof DeviceOrientationEvent;
  }, { permissionRequired: language === 'pl', native });
  await mockScheduleHero(page, language);
  await page.goto('/schedule');
  const hero=page.getByRole('region',{name:language==='en'?'Your upcoming shifts':'Twoje najbliższe zmiany'});
  await expectRouteReady(hero, '/schedule');
  await expect(page.getByText('Hero diagnostics', { exact: true })).toHaveCount(0);
  await expect(hero.getByRole('heading',{level:1})).toHaveText(language==='en'?'Hey, Oleh':'Cześć, Oleh');
  await expect(hero.getByText(language==='en'?'Ends in 4h 0m':'Koniec za 4 godz. 0 min')).toBeVisible();
  await expect(hero.getByText(language==='en'?'Starts in 20h 0m':'Początek za 20 godz. 0 min')).toBeVisible();
  await expect(page.getByRole('button',{name:'Clock in'})).toHaveCount(0);
  for(const width of [320,390,768]) {
    await page.setViewportSize({width,height:844});
    await expect(hero).toBeVisible();
    await hero.evaluate(element=>Promise.all(element.getAnimations({subtree:true}).map(animation=>animation.finished)));
    expect(await hero.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
    const headings=hero.getByRole('heading',{level:2});
    await expect(headings).toHaveCount(2);
    const difference=await headings.evaluateAll(elements=>Math.abs(elements[0].getBoundingClientRect().y-elements[1].getBoundingClientRect().y));
    expect(difference).toBeLessThan(2);
    if(width===390) await hero.screenshot({path:test.info().outputPath('schedule-hero-'+language+'.png')});
  }
  const original = await hero.boundingBox();
  const surface = hero.locator(':scope > div[aria-hidden="true"]');
  const material = await surface.evaluate(element => ({
    transform: getComputedStyle(element, '::before').transform,
    intensity: getComputedStyle(element).getPropertyValue('--hero-iridescence-intensity').trim(),
    hitTest: getComputedStyle(element).pointerEvents,
    safeArea: getComputedStyle(element.parentElement!, '::before').backgroundImage,
    rootBackground: getComputedStyle(document.documentElement).getPropertyValue('--schedule-hero-background'),
  }));
  expect(Number(material.intensity)).toBe(0.40);
  expect(material.hitTest).toBe('none');
  expect(material.safeArea).toBe(material.rootBackground);
  const activation = hero.getByRole('button', {
    name: language === 'pl' ? pl["Enable tilt reflections"] : "Enable tilt reflections", exact: true,
  });
  const permissionRequired = await page.evaluate(() =>
    typeof (window.DeviceOrientationEvent as (typeof DeviceOrientationEvent & { requestPermission?: unknown }) | undefined)
      ?.requestPermission === "function",
  );
  expect(permissionRequired || language !== "pl").toBe(true);
  if (permissionRequired) {
    await expect(activation).toBeVisible();
    await activation.click();
    await expect(activation).toHaveCount(0);
  }
  await expect(page.locator('html')).toHaveAttribute('data-hero-sensor-ready', 'true');
  if (native) {
    const readContent = () => hero.evaluate(element => {
      const [date, clock] = element.querySelectorAll('time');
      const layers = [date, element.querySelector('h1')!, clock, element.querySelector('h2')!];
      return layers.map(layer => {
        const { x, y, width, height } = layer.getBoundingClientRect();
        return {
          x: x + width / 2,
          y: y + height / 2,
          width,
          height,
          transform: getComputedStyle(layer).transform,
        };
      });
    });
    const readGlass = () => hero.getByRole('heading', { level: 2 }).first().evaluate(heading =>
      getComputedStyle(heading.parentElement!.parentElement!, '::before').transform,
    );
    const cdp = await context.newCDPSession(page);
    const captures = new Map<string, Awaited<ReturnType<Page['screenshot']>>>();
    const apply = async (label: string, alpha: number, beta: number, gamma: number, x: number, y: number) => {
      await cdp.send('DeviceOrientation.setDeviceOrientationOverride', { alpha, beta, gamma });
      await expect(page.locator('html')).toHaveAttribute('data-last-hero-orientation', JSON.stringify([alpha, beta, gamma].map(angle => Math.round(angle * 10) / 10)));
      await expect.poll(async () => {
        await page.clock.runFor(450);
        return hero.evaluate(el => ['--hero-tilt-x', '--hero-tilt-y'].map(key => Math.sign(Number(el.style.getPropertyValue(key)))));
      }).toEqual([x, y]);
      const transform = await surface.evaluate(el => {
        const color = getComputedStyle(el, '::before').transform;
        const specular = new DOMMatrixReadOnly(getComputedStyle(el, '::after').transform);
        return { color, specularX: specular.m41, specularY: specular.m42 };
      });
      if (label === 'left' || label === 'right') {
        expect(Math.abs(transform.specularX) / original!.width).toBeGreaterThan(0.40);
      }
      if (label === 'up' || label === 'down') {
        expect(Math.abs(transform.specularY) / original!.height).toBeGreaterThan(0.35);
      }
      if (label !== 'neutral' && label !== 'reported-a') expect(transform.color).not.toBe(material.transform);
      expect(await hero.boundingBox()).toEqual(original);
      if (['neutral','left','right','down'].includes(label)) {
        captures.set(label, await hero.screenshot({path:test.info().outputPath(label+'.png'), style:'time { visibility: hidden }'}));
      }
      return transform.color;
    };
    try {
      await apply('neutral', 0, 0, 0, 0, 0);
      const neutralContent = await readContent();
      const neutralGlass = await readGlass();
      const left = await apply('left', 0, 0, -35, -1, 0);
      const leftContent = await readContent();
      const leftGlass = await readGlass();
      expect(await apply('right', 0, 0, 35, 1, 0)).not.toBe(left);
      const rightContent = await readContent();
      expect(await readGlass()).not.toBe(leftGlass);
      for (let index = 0; index < neutralContent.length; index++) {
        expect(leftContent[index].x).toBeLessThan(neutralContent[index].x);
        expect(rightContent[index].x).toBeGreaterThan(neutralContent[index].x);
        expect(rightContent[index].transform).not.toBe(leftContent[index].transform);
      }
      expect(rightContent[2].x - leftContent[2].x).toBeGreaterThan(rightContent[1].x - leftContent[1].x);
      const down = await apply('down', 0, 35, 0, 0, 1);
      expect((await readContent())[1].y).toBeGreaterThan(neutralContent[1].y);
      expect(await readGlass()).not.toBe(neutralGlass);
      expect(await apply('up', 0, -35, 0, 0, -1)).not.toBe(down);
      for (const [first, second] of [['neutral', 'left'], ['left', 'right'], ['neutral', 'down']]) {
        expect(captures.get(first)!.equals(captures.get(second)!)).toBe(false);
      }
      const diagonal = await apply('diagonal', 0, 25, 25, 1, 1);
      const diagonalContent = (await readContent()).map(layer => layer.transform);
      await page.clock.runFor(2_100);
      expect((await readContent()).map(layer => layer.transform)).toEqual(diagonalContent);
      expect(await surface.evaluate(el => getComputedStyle(el, '::before').transform)).toBe(diagonal);
      const a = await apply('reported-a', 22.2576, 60.1169, -59.6115, -1, 1);
      expect(await apply('reported-b', 50.6193, 63.2905, 10.8033, 1, 1)).not.toBe(a);
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await expect.poll(() => surface.evaluate(el => getComputedStyle(el, '::before').transform)).toBe(material.transform);
      expect(await readGlass()).toBe('none');
      const staticContent = await readContent();
      staticContent.forEach((layer, index) => {
        expect(layer.transform).toBe('none');
        for (const axis of ['x', 'y', 'width', 'height'] as const) {
          expect(Math.abs(layer[axis] - neutralContent[index][axis])).toBeLessThan(0.5);
        }
      });
      await page.emulateMedia({ reducedMotion: 'no-preference' });
    } finally {
      await cdp.send('DeviceOrientation.clearDeviceOrientationOverride');
      await cdp.detach();
    }
  } else {
  await page.evaluate(() => {
    for (const [beta, gamma] of [[15, 5], [50, -30]]) {
      window.dispatchEvent(Object.assign(new Event('deviceorientation'), { beta, gamma }));
    }
  });
  await page.clock.runFor(650);
  expect(await surface.evaluate(element => getComputedStyle(element, '::before').transform)).not.toBe(material.transform);
    expect(await hero.boundingBox()).toEqual(original);
  }
  if (!native && language === 'en') await hero.screenshot({path:test.info().outputPath('schedule-hero-tilted.png')});
  await expect(hero.getByRole('heading', { level: 1 })).toBeVisible();
  await page.clock.fastForward(60_000);
  await expect(hero.getByText(language==='en'?'Ends in 3h 59m':'Koniec za 3 godz. 59 min')).toBeVisible();
  await page.clock.fastForward(24*60*60*1000);
  await expect(hero.getByText(language==='en'?'Day off':'Dzień wolny')).toBeVisible();

  const scheduleSelector = page.getByRole('button', {
    name: language === 'en' ? 'Select schedule. Current schedule: Front Desk' : 'Wybierz grafik. Aktualny grafik: Front Desk',
  });
  await scheduleSelector.click();
  const scheduleDialog = page.getByRole('dialog');
  await expect(scheduleDialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(scheduleDialog).toHaveCount(0);

  await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }));
  await expect(hero).not.toBeInViewport();
  await expect(page.locator('html')).not.toHaveAttribute('data-hero-sensor-ready', 'true');
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
  await expect(hero).toBeInViewport();
  await expect(page.locator('html')).toHaveAttribute('data-hero-sensor-ready', 'true');

  await page.getByRole('link', { name: language === 'en' ? 'Profile' : 'Profil', exact: true }).click();
  await expect(page).toHaveURL(/\/profile$/);
  await expect(hero).toHaveCount(0);
  await expect(page.locator('html')).not.toHaveAttribute('data-hero-sensor-ready', 'true');
 });
}

type FallbackCase = "unsupported" | "denied" | "granted-silent" | "invalid-only" | "reduced-motion";
const fallbackCases: FallbackCase[] = ["unsupported", "denied", "granted-silent", "invalid-only", "reduced-motion"];

for (const mode of fallbackCases) {
  test("static Hero retains polished mobile fallback: " + mode, async ({ page }) => {
    test.skip(!test.info().project.use.isMobile, "Mobile fallback layout contract");
    await page.emulateMedia({ reducedMotion: mode === "reduced-motion" ? "reduce" : "no-preference" });
    await page.clock.install({ time: new Date("2026-09-19T10:00:00Z") });
    await page.addInitScript(mode => {
      localStorage.setItem("gf3.auth.access-token", "hero-test");
      sessionStorage.setItem("gf3.pwa.install.dismissed", "1");
      const calls: Array<boolean | null> = [];
      const requestPermission = async () => {
        calls.push(navigator.userActivation?.isActive ?? null);
        return mode === "denied" ? "denied" : "granted";
      };
      Object.defineProperty(window, "DeviceOrientationEvent", {
        configurable: true,
        value: mode === "unsupported" ? undefined : mode === "invalid-only" ? class extends Event {}
          : Object.assign(class extends Event {}, { requestPermission }),
      });
      Object.defineProperty(window, "__heroFallbackCalls", { value: calls });
    }, mode);
    await mockScheduleHero(page, "en");
    await page.goto("/schedule");
    const hero = page.getByRole("region", { name: "Your upcoming shifts" });
    await expectRouteReady(hero, "/schedule");
    await page.clock.runFor(1_000);
    const activation = hero.getByRole("button", { name: "Enable tilt reflections" });
    const readCalls = () => page.evaluate(() => (window as Window & { __heroFallbackCalls?: Array<boolean | null> }).__heroFallbackCalls ?? []);
    expect(await readCalls()).toEqual([]);
    if (mode === "denied" || mode === "granted-silent") {
      await activation.click();
      await expect(activation).toHaveCount(0, { timeout: 1_000 });
      const calls = await readCalls();
      expect(calls).toHaveLength(1);
      expect(calls[0]).not.toBe(false); // WebKit can omit UserActivation; click remains mandatory.
    } else {
      await expect(activation).toHaveCount(0);
    }
    await expect(page.getByRole("complementary", { name: "Hero orientation diagnostics" })).toHaveCount(0);
    await expect(hero.getByRole("heading", { name: "Hey, Oleh" })).toBeVisible();
    await expect(hero.getByText("Ends in 4h 0m")).toBeVisible();
    await expect(hero.getByText("Starts in 20h 0m")).toBeVisible();

    const appearance = () => hero.evaluate(el => {
      const css = getComputedStyle(el);
      const material = el.querySelector(':scope > div[aria-hidden="true"]')!;
      const surface = getComputedStyle(material);
      const innerColor = getComputedStyle(material, "::before");
      const reflection = getComputedStyle(material, "::after");
      const headings = [...el.querySelectorAll("h2")];
      const rect = el.getBoundingClientRect();
      return {
        layout: [rect.x, rect.y, rect.width, rect.height, ...headings.map(h => h.getBoundingClientRect().y)],
        tilt: ["--hero-tilt-x", "--hero-tilt-y"].map(key => css.getPropertyValue(key).trim()),
        overflow: el.scrollWidth - el.clientWidth,
        corner: parseFloat(css.borderBottomLeftRadius),
        shadow: css.boxShadow,
        base: css.backgroundImage,
        pointerEvents: surface.pointerEvents,
        material: innerColor.backgroundImage,
        materialOpacity: Number(innerColor.opacity),
        reflection: reflection.backgroundImage,
        reflectionOpacity: Number(reflection.opacity),
        transforms: [innerColor.transform, reflection.transform, getComputedStyle(el.querySelector("h1")!).transform,
          ...headings.map(h => getComputedStyle(h).transform)],
      };
    });
    // Entrance animations are an intentional part of the static design; let them finish before measuring geometry.
    await hero.evaluate(async el => {
      await document.fonts.ready;
      const animations = el.getAnimations({ subtree: true });
      for (let parent = el.parentElement; parent; parent = parent.parentElement) animations.push(...parent.getAnimations());
      await Promise.all(animations.filter(a => a.playState === "running" && Number.isFinite(a.effect?.getComputedTiming().endTime))
        .map(animation => animation.finished.catch(() => {})));
    });
    const before = await appearance();
    expect(before.tilt).toEqual(["0", "0"]);
    expect(before.corner).toBeGreaterThanOrEqual(24);
    expect(before.shadow).not.toBe("none");
    expect(before.base).toContain("linear-gradient");
    expect(before.material).toContain("radial-gradient");
    expect(before.materialOpacity).toBe(0.40);
    expect(before.reflection).toContain("linear-gradient");
    expect(before.reflectionOpacity).toBe(0.45);
    expect(before.pointerEvents).toBe("none");
    expect(before.overflow).toBeLessThanOrEqual(1);
    expect(Math.abs(before.layout[4] - before.layout[5])).toBeLessThan(2);
    expect(before.transforms.every(value => !/NaN|Infinity/i.test(value))).toBe(true);
    expect(before.transforms.slice(2).every(t => mode === "reduced-motion" ? t === "none" : t.startsWith("matrix"))).toBe(true);

    if (mode === "unsupported" || mode === "denied" || mode === "invalid-only" || mode === "reduced-motion") {
      await page.evaluate(valid => {
        const readings = valid ? [[0, 0], [45, 50]] : [[null, 90], [NaN, 0], [10, Infinity], [10, undefined]];
        for (const [beta, gamma] of readings) {
          window.dispatchEvent(Object.assign(new Event("deviceorientation"), { beta, gamma }));
        }
      }, mode !== "invalid-only");
    }
    await page.clock.runFor(1_000);
    expect(await appearance()).toEqual(before);
  });
}
