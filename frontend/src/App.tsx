import './styles/native-client.css';
import { isAndroidClient, isLocalAndroid, openServiceConnection } from './native-client';
import { enterAndroidSession } from './android-session';
import { initialBoot, markVisualReady } from './boot';
import { FormEvent, useEffect, useRef, useState } from "react";
import { Compass } from "lucide-react";
import {
  authorize,
  getAuthStatus,
  getHealth,
  logout,
  type AuthStatus,
  type Health,
} from "./api";
import Workspace from "./Workspace";

type LoadState = "loading" | "ready" | "error";

const bootAuth: AuthStatus | null =
  initialBoot?.auth?.authenticated ? initialBoot.auth : null;

let initialAuthRequest: Promise<AuthStatus> | null =
  typeof window !== "undefined" && isLocalAndroid && !bootAuth ? getAuthStatus() : null;
initialAuthRequest?.catch(() => {});

function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [auth, setAuth] = useState<AuthStatus | null>(bootAuth);
  const [loadState, setLoadState] = useState<LoadState>(bootAuth ? "ready" : "loading");
  const [error, setError] = useState("");

  useEffect(() => {
    if (bootAuth) return;
    const req = initialAuthRequest ?? getAuthStatus();
    initialAuthRequest = null;
    req
      .then(authResult => {
        setAuth(authResult);setLoadState("ready");
        if(!authResult.authenticated)void getHealth().then(setHealth).catch(()=>{});
      })
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : "无法连接本地服务");
        setLoadState("error");
      });
  }, []);

  if (loadState === "loading") return <LoadingScreen />;
  if (loadState === "error") return <ErrorScreen message={error} />;

  if (!auth?.authenticated) {
    return (
      <AuthorizationScreen
        health={health}
        error={error}
        onAuthorized={(nextAuth) => {
          setAuth(nextAuth);
          setError("");
        }}
        onError={setError}
      />
    );
  }

  return (
    <Workspace
      health={health}
      identity={auth.identity}
      onLogout={async () => {
        await logout();
        setAuth({ authenticated: false, identity: null });
      }}
    />
  );
}

function LoadingScreen() {
  return (
    <main className="launch-screen" role="status" aria-label="正在打开学海无涯"><span className="launch-mark" aria-hidden="true"/><span>学海无涯</span><small>打开学习首页</small></main>
  );
}

function ErrorScreen({ message }: { message: string }) {
  useEffect(() => { markVisualReady('app-visual-ready'); }, []);
  return (
    <main className={`shell shell--center${isAndroidClient ? " shell--android" : ""}`}>
      <p className="eyebrow">NAUTILUS / CONNECTION</p>
      <h1>{isAndroidClient ? "服务未响应" : "本地服务未响应"}</h1>
      <p className="lead">{message}</p>
      <button className="button button--dark" onClick={() => window.location.reload()}>
        重新连接
      </button>
      {isAndroidClient && !isLocalAndroid && <button className="text-button" onClick={openServiceConnection}>更换服务地址</button>}
    </main>
  );
}

function AuthorizationScreen({
  health,
  error,
  onAuthorized,
  onError,
}: {
  health: Health | null;
  error: string;
  onAuthorized: (auth: AuthStatus) => void;
  onError: (message: string) => void;
}) {
  const [accessToken, setAccessToken] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const nativeEntry = useRef<AbortController | null>(null);
  useEffect(() => { markVisualReady('app-visual-ready'); }, []);
  useEffect(() => () => nativeEntry.current?.abort(), []);

  async function handleNativeEntry() {
    const controller = new AbortController(); nativeEntry.current = controller;
    setSubmitting(true); onError('');
    try {
      await enterAndroidSession(controller.signal);
      if (controller.signal.aborted) return;
      const next = await getAuthStatus();
      if (controller.signal.aborted) return;
      if (!next.authenticated) throw new Error('本机会话未能恢复，请重试。');
      onAuthorized(next);
    } catch (reason) {
      if (!controller.signal.aborted) onError(reason instanceof Error ? reason.message : '本机会话未能恢复，请重试。');
    } finally {
      if (nativeEntry.current === controller) nativeEntry.current = null;
      if (!controller.signal.aborted) setSubmitting(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    onError("");
    try {
      onAuthorized(await authorize(accessToken));
      setAccessToken("");
    } catch (reason: unknown) {
      onError(reason instanceof Error ? reason.message : "授权失败");
    } finally {
      setSubmitting(false);
    }
  }

  if (isLocalAndroid) return (
    <main className="shell shell--center shell--android">
      <span className="brand-mark" aria-hidden="true"><Compass size={28} strokeWidth={1.7} /></span>
      <h1>学海无涯</h1>
      {error && <p className="form-error" role="alert">{error}</p>}
      <button className="button button--accent" disabled={submitting} onClick={() => void handleNativeEntry()}>
        {submitting ? '正在进入…' : '继续学习'}
      </button>
    </main>
  );

  return (
    <main className={`shell shell--auth${isAndroidClient ? " shell--android" : ""}`}>
      <header className="masthead">
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true"><Compass size={22} strokeWidth={1.7} /></span>
          <div><p className="eyebrow">NAUTILUS</p><p className="brand-name">学海无涯</p></div>
        </div>
        {!isAndroidClient && <ServiceBadge health={health} />}
      </header>
      <section className="auth-layout">
        <div className="auth-intro">
          <p className="eyebrow">LOCAL WORKSPACE</p>
          <h1>授权此设备，继续学习。</h1>
          <p className="lead">{isAndroidClient ? "输入服务端提供的授权码。授权后可直接继续学习。" : "在运行服务的本地主机读取本次启动生成的授权码，再手动输入。授权成功后，除非主动登出，否则无需重复授权。"}</p>
        </div>
        <div className="auth-stack">
          {!isAndroidClient && <section className="auth-code-card" aria-label="获取授权码">
            <div className="auth-code-card__heading">
              <div><p className="eyebrow">LOCAL ACCESS</p><h2>在服务主机获取授权码</h2></div>
            </div>
            <p>在运行 Nautilus 的 WSL2 终端，读取启动脚本显示的授权码文件路径；默认路径为 <code>tmp/access-token</code>。授权码仅保存在服务主机，请在下方手动输入。</p>
          </section>}

          <form className="auth-form" onSubmit={handleSubmit}>
            <div className="form-heading"><p className="eyebrow">DEVICE ACCESS</p><h2>输入授权码</h2></div>
            <label htmlFor="access-token">授权码</label>
            <input
              id="access-token"
              type="password"
              value={accessToken}
              onChange={(event) => setAccessToken(event.target.value)}
              placeholder={isAndroidClient ? "输入授权码" : "粘贴或手动输入本地主机读取的授权码"}
              autoComplete="off"
              required
            />
            {error && <p className="form-error" role="alert">{error}</p>}
            <button className="button button--accent" disabled={submitting}>{submitting ? "正在授权" : "进入工作区"}</button>
            {isAndroidClient ? <button type="button" className="text-button" onClick={openServiceConnection}>更换服务地址</button> : <p className="form-hint">服务每次启动都会轮换授权码；主动登出后需要重新授权。</p>}
          </form>
        </div>
      </section>
    </main>
  );
}

function ServiceBadge({ health }: { health: Health | null }) {
  const isOnline = health?.status === "ok";
  return <span className={`service-badge${isOnline ? "" : " service-badge--offline"}`}><span className="status-dot" />{isOnline ? "服务在线" : "等待服务"}</span>;
}

export default App;
