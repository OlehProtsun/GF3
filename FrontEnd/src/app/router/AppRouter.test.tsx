import { beforeEach as beforeEnglishTest } from "vitest";
import { setLanguage as setTestLanguage } from "@shared/i18n";
import { act, render, screen, waitFor } from "@testing-library/react";
import { use } from "react";
import type { PropsWithChildren } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthSession } from "@entities/auth/model/types";
import { AppRouter } from "./AppRouter";

beforeEnglishTest(() => setTestLanguage("en"));

const auth = vi.hoisted(() => ({
  status: "authenticated" as "authenticated" | "unauthenticated" | "loading",
  session: null as AuthSession | null,
  protectedMount: vi.fn(),
  installReady: null as Promise<void> | null,
}));
vi.mock("@app/providers/AuthProvider", () => ({ useAuth: () => auth }));
vi.mock("@app/layouts/overlay-sidebar-layout", () => ({ OverlaySidebarLayout: ({ children }: PropsWithChildren) => <>{children}</> }));
vi.mock("@app/layouts/employee-workspace-layout", () => ({ EmployeeWorkspaceLayout: ({ children }: PropsWithChildren) => <>{children}</> }));
vi.mock("@app/layouts/manager-phone-layout", () => ({ ManagerPhoneLayout: ({ children }: PropsWithChildren) => <>{children}</> }));
vi.mock("./PageTransition", () => ({ PageTransition: ({ children }: PropsWithChildren) => <>{children}</> }));
vi.mock("@entities/regulations/ui/RegulationAcceptanceGate", () => ({ RegulationAcceptanceGate: () => null }));
vi.mock("@pages/home", () => ({ HomePage: () => { return <div>HomePage</div>; } }));
vi.mock("@pages/manager-phone", () => ({ ManagerPhoneHomePage: () => <div>ManagerPhoneHomePage</div> }));
vi.mock("@pages/manager-urlop", () => ({ ManagerUrlopPage: () => <div>ManagerUrlopPage</div>, ManagerUrlopListPage: () => <div>ManagerUrlopListPage</div> }));
vi.mock("@pages/employee-notifications", () => ({ EmployeeNotificationsPage: () => { return <div>EmployeeNotificationsPage</div>; } }));
vi.mock("@pages/employee-availability", () => ({ EmployeeAvailabilityPage: () => { return <div>EmployeeAvailabilityPage</div>; } }));
vi.mock("@pages/employee-schedule", () => ({ EmployeeSchedulePage: () => { return <div>EmployeeSchedulePage</div>; } }));
vi.mock("@pages/employee-swap", () => ({ EmployeeSwapPage: () => { return <div>EmployeeSwapPage</div>; } }));
vi.mock("@pages/employee-account", () => ({ EmployeeAccountPage: () => { return <div>EmployeeAccountPage</div>; } }));
vi.mock("@pages/employee-install", () => ({ EmployeeInstallPage: function EmployeeInstallPage() {
  if (auth.installReady) use(auth.installReady);
  return <section data-testid="install-page" />;
} }));
vi.mock("@pages/login", () => ({ LoginPage: () => { return <div>LoginPage</div>; } }));
vi.mock("@pages/password-recovery", () => ({ PasswordRecoveryPage: () => { return <div>PasswordRecoveryPage</div>; } }));
vi.mock("@pages/shop-list", () => ({ ShopListPage: () => { return <div>ShopListPage</div>; } }));
vi.mock("@pages/shop-profile", () => ({ ShopProfilePage: () => { return <div>ShopProfilePage</div>; } }));
vi.mock("@pages/shop-edit", () => ({ ShopEditPage: () => { return <div>ShopEditPage</div>; } }));
vi.mock("@pages/availability", () => ({ AvailabilityPage: () => { return <div>AvailabilityPage</div>; } }));
vi.mock("@pages/availability-edit", () => ({ AvailabilityEditPage: () => { return <div>AvailabilityEditPage</div>; } }));
vi.mock("@pages/availability-profile", () => ({ AvailabilityProfilePage: () => { return <div>AvailabilityProfilePage</div>; } }));
vi.mock("@pages/container", () => ({ ContainerPage: () => { return <div>ContainerPage</div>; } }));
vi.mock("@pages/container-graph-profile", () => ({ ContainerGraphProfilePage: () => { return <div>ContainerGraphProfilePage</div>; } }));
vi.mock("@pages/container-graph-edit", () => ({ ContainerGraphEditPage: () => { return <div>ContainerGraphEditPage</div>; } }));
vi.mock("@pages/information", () => ({ InformationPage: () => { auth.protectedMount(); return <div>InformationPage</div>; } }));
vi.mock("@pages/communications", () => ({ CommunicationsPage: () => { return <div>CommunicationsPage</div>; } }));
vi.mock("@pages/database", () => ({ DataBasePage: () => { auth.protectedMount(); return <div>DataBasePage</div>; } }));
vi.mock("@pages/manager-account", () => ({ ManagerAccountPage: () => { return <div>ManagerAccountPage</div>; } }));
vi.mock("@pages/employee-list", () => ({ EmployeeListPage: () => { return <div>EmployeeListPage</div>; } }));
vi.mock("@pages/employee-profile", () => ({ EmployeeProfilePage: () => { return <div>EmployeeProfilePage</div>; } }));
vi.mock("@pages/employee-edit", () => ({ EmployeeEditPage: () => { return <div>EmployeeEditPage</div>; } }));

function manager(privilege?: boolean): AuthSession {
  return { role: "manager", userName: "manager", displayName: "Synthetic manager", isSystemManager: privilege };
}
const employee: AuthSession = { role: "employee", userName: "manager", displayName: "Synthetic employee", isSystemManager: true };
function mount(path: string) {
  window.history.replaceState({}, "", path);
  return render(<AppRouter />);
}

function appendSplash() {
  const splash = document.createElement("div");
  splash.id = "gf3-startup-splash";
  document.body.append(splash);
  return splash;
}

it("keeps the splash through auth and the first suspended route, then shows the blank install page", async () => {
  let release!: () => void;
  auth.installReady = new Promise<void>(resolve => { release = resolve; });
  auth.status = "loading";
  auth.session = null;
  const splash = appendSplash();
  const view = mount("/install");
  expect(splash).toBeInTheDocument();
  auth.status = "authenticated";
  auth.session = employee;
  view.rerender(<AppRouter />);
  expect(splash).toBeInTheDocument();
  expect(screen.queryByTestId("install-page")).toBeNull();
  await act(async () => release());
  expect(await screen.findByTestId("install-page")).toBeEmptyDOMElement();
  expect(splash).not.toBeInTheDocument();
  auth.installReady = null;
});

it("finishes the splash after the login redirect for anonymous visitors", async () => {
  auth.status = "unauthenticated";
  auth.session = null;
  const splash = appendSplash();
  mount("/install");
  expect(await screen.findByText("LoginPage")).toBeVisible();
  expect(splash).not.toBeInTheDocument();
  expect(window.location.pathname).toBe("/login");
  auth.status = "authenticated";
});

describe("AppRouter system access", () => {
  it.each([["/urlop", "ManagerUrlopListPage"], ["/urlop/1", "ManagerUrlopPage"]])("Urlop route %s is available in manager PC mode", async (path, page) => {
    auth.session = { ...manager(), workspaceMode: "pc" };
    mount(path);
    expect(await screen.findByText(page)).toBeInTheDocument();
    expect(window.location.pathname).toBe(path);
  });
  it.each(["/urlop", "/urlop/1"])("employees cannot enter %s", async path => {
    auth.session = employee; mount(path);
    await screen.findByText("EmployeeNotificationsPage");
    expect(screen.queryByText("ManagerUrlopPage")).toBeNull();
    expect(screen.queryByText("ManagerUrlopListPage")).toBeNull();
  });
  it.each(["/urlop", "/urlop/1"])("anonymous users cannot enter %s", async path => {
    auth.status = "unauthenticated"; auth.session = null; mount(path);
    await screen.findByText("LoginPage");
    expect(screen.queryByText("ManagerUrlopPage")).toBeNull();
    expect(screen.queryByText("ManagerUrlopListPage")).toBeNull();
  });
  it.each(["/urlop", "/urlop/1"])("manager phone cannot enter %s", async path => {
    auth.session = { ...manager(), workspaceMode: "phone" }; mount(path);
    await screen.findByText("ManagerPhoneHomePage");
    expect(window.location.pathname).toBe("/");
    expect(screen.queryByText("ManagerUrlopPage")).toBeNull();
    expect(screen.queryByText("ManagerUrlopListPage")).toBeNull();
  });
  it("preserves a swap link through login", async () => {
    auth.status = "unauthenticated";
    auth.session = null;
    const page = mount("/swap?swapId=42");
    expect(await screen.findByText("LoginPage")).toBeInTheDocument();
    expect(window.location.search).toBe("?returnTo=%2Fswap%3FswapId%3D42");
    auth.status = "authenticated";
    auth.session = employee;
    page.rerender(<AppRouter />);
    expect(await screen.findByText("EmployeeSwapPage")).toBeInTheDocument();
    expect(window.location.search).toBe("?swapId=42");
  });

  it("opens an authenticated employee swap link directly", async () => {
    auth.session = employee;
    mount("/swap?swapId=42");
    expect(await screen.findByText("EmployeeSwapPage")).toBeInTheDocument();
    expect(window.location.search).toBe("?swapId=42");
  });

  it.each(["https://evil.example", "//evil.example", "/swap?swapId=1&returnTo=//evil.example", "/swap?swapId=-1"])("rejects return target %s", async target => {
    auth.session = employee;
    mount(`/login?returnTo=${encodeURIComponent(target)}`);
    expect(await screen.findByText("EmployeeNotificationsPage")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
  });

  it("ignores employee return targets for managers", async () => {
    auth.session = manager();
    mount("/login?returnTo=%2Fswap%3FswapId%3D42");
    expect(await screen.findByText("HomePage")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
  });

  beforeEach(() => {
    auth.status = "authenticated";
    auth.session = manager(false);
    auth.protectedMount.mockClear();
    window.history.replaceState({}, "", "/");
  });

  for (const [path, page] of [["/database", "DataBasePage"]]) {
    it(`allows a system manager at ${path}`, async () => {
      auth.session = manager(true);
      mount(path);
      expect(await screen.findByText(page)).toBeInTheDocument();
      expect(window.location.pathname).toBe(path);
    });
    it.each([false, undefined])(`redirects a non-system manager at ${path} with flag %s`, async privilege => {
      auth.session = manager(privilege);
      const historyLength = window.history.length;
      mount(path);
      expect(await screen.findByText("HomePage")).toBeInTheDocument();
      expect(window.location.pathname).toBe("/");
      expect(window.history.length).toBe(historyLength);
      expect(auth.protectedMount).not.toHaveBeenCalled();
    });
    it(`redirects employees at ${path}`, async () => {
      auth.session = employee;
      mount(path);
      expect(await screen.findByText("EmployeeNotificationsPage")).toBeInTheDocument();
      expect(window.location.pathname).toBe("/");
      expect(auth.protectedMount).not.toHaveBeenCalled();
    });
    it(`redirects system managers in phone mode at ${path}`, async () => {
      auth.session = { ...manager(true), workspaceMode: "phone" };
      mount(path);
      expect(await screen.findByText("ManagerPhoneHomePage")).toBeInTheDocument();
      expect(window.location.pathname).toBe("/");
      expect(auth.protectedMount).not.toHaveBeenCalled();
    });
    it(`redirects anonymous users at ${path}`, async () => {
      auth.session = null;
      auth.status = "unauthenticated";
      mount(path);
      expect(await screen.findByText("LoginPage")).toBeInTheDocument();
      expect(window.location.pathname).toBe("/login");
      expect(auth.protectedMount).not.toHaveBeenCalled();
    });
    it(`waits for restored auth then denies ${path}`, async () => {
      auth.session = null;
      auth.status = "loading";
      const view = mount(path);
      expect(screen.getByRole("status", { name: "Loading page" })).toBeInTheDocument();
      expect(window.location.pathname).toBe(path);
      expect(auth.protectedMount).not.toHaveBeenCalled();
      auth.session = manager(false);
      auth.status = "authenticated";
      view.rerender(<AppRouter />);
      expect(await screen.findByText("HomePage")).toBeInTheDocument();
      expect(auth.protectedMount).not.toHaveBeenCalled();
    });
    it(`clears previous account access at ${path} after logout and restoration`, async () => {
      auth.session = manager(true);
      const view = mount(path);
      await screen.findByText(page);
      auth.session = null;
      auth.status = "unauthenticated";
      view.rerender(<AppRouter />);
      await screen.findByText("LoginPage");
      auth.session = manager(false);
      auth.status = "authenticated";
      view.rerender(<AppRouter />);
      await screen.findByText("HomePage");
      auth.protectedMount.mockClear();
      window.history.pushState({}, "", path);
      window.dispatchEvent(new PopStateEvent("popstate"));
      await waitFor(() => expect(window.location.pathname).toBe("/"));
      expect(auth.protectedMount).not.toHaveBeenCalled();
    });
  }

  it.each([true, false, undefined])("allows all manager privileges on Information (%s)", async privilege => {
    auth.session = manager(privilege); mount("/information");
    expect(await screen.findByText("InformationPage")).toBeInTheDocument();
  });
  it("denies employee and then unauthenticated direct Information views", async () => {
    auth.session = employee;
    const view = mount("/information");
    await screen.findByText("EmployeeNotificationsPage");
    auth.session = null; auth.status = "unauthenticated"; view.unmount(); mount("/information");
    await screen.findByText("LoginPage");
    expect(auth.protectedMount).not.toHaveBeenCalled();
  });
  it.each([["/communications", "CommunicationsPage"], ["/shop", "ShopListPage"], ["/manager-profile", "ManagerAccountPage"]])("keeps regular manager route %s", async (path, page) => {
    mount(path);
    expect(await screen.findByText(page)).toBeInTheDocument();
    expect(window.location.pathname).toBe(path);
  });
  it.each([["/schedule", "EmployeeSchedulePage"], ["/availability", "EmployeeAvailabilityPage"], ["/profile", "EmployeeAccountPage"]])("keeps employee route %s", async (path, page) => {
    auth.session = employee;
    mount(path);
    expect(await screen.findByText(page)).toBeInTheDocument();
    expect(window.location.pathname).toBe(path);
  });
});
