import { useState } from 'react';
import { ArrowRight, Eye, EyeOff, Globe2, KeyRound, Mail, ShieldCheck } from 'lucide-react';
import { authForgotPassword, authGoogleUrl, authResetPassword } from '../services/api.js';
import { useAuth } from '../auth/AuthContext.jsx';

function BrandLink() {
  return <a className="welcome-brand login-brand" href="#welcome" aria-label="ResilMap home"><span className="welcome-brand-mark"><Globe2 size={24}/></span><span><b>ResilMap</b><small>Resilience intelligence</small></span></a>;
}

function GoogleButton({ label = 'Continue with Google' }) {
  return <a className="auth-google-button" href={authGoogleUrl()}><span className="google-g">G</span>{label}</a>;
}

function AuthCard({ icon: Icon = ShieldCheck, eyebrow, title, children, footer }) {
  return <main className="demo-login-page auth-page"><BrandLink/><section className="demo-login-card auth-card">
    <div className="demo-login-icon"><Icon size={24}/></div><div className="welcome-eyebrow"><span/>{eyebrow}</div>
    <h1>{title}</h1>{children}{footer && <div className="auth-footer">{footer}</div>}
  </section></main>;
}

function Message({ children, tone = 'error' }) {
  return children ? <div className={`auth-message ${tone}`} role={tone === 'error' ? 'alert' : 'status'}>{children}</div> : null;
}

function PasswordInput({ label, name = 'password', autoComplete, value, onChange, required = true, minLength = 12 }) {
  const [visible, setVisible] = useState(false);
  return <label>{label}<span className="auth-password-wrap"><input type={visible ? 'text' : 'password'} name={name} autoComplete={autoComplete} value={value} onChange={onChange} required={required} minLength={minLength} maxLength={256}/><button type="button" className="password-toggle" aria-label={visible ? 'Hide password' : 'Show password'} onClick={() => setVisible((current) => !current)}>{visible ? <EyeOff size={17}/> : <Eye size={17}/>}</button></span></label>;
}

export function LoginPage() {
  const { login } = useAuth();
  const [error, setError] = useState(new URLSearchParams(window.location.hash.split('?')[1] || '').get('auth_error'));
  const [busy, setBusy] = useState(false);
  const [password, setPassword] = useState('');
  const errorText = error === 'google' ? 'Google sign-in could not be completed. Please try again.' : error === 'google_unconfigured' ? 'Google sign-in is not configured on this server yet.' : error === 'account_exists' ? 'An account already uses this email. Sign in with that account; Google account linking is not enabled.' : error;
  async function submit(event) {
    event.preventDefault(); setError(''); setBusy(true);
    const data = new FormData(event.currentTarget);
    try { await login({ email: data.get('email'), password, remember_me: data.get('remember_me') === 'on' }); window.location.hash = 'dashboard'; }
    catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  return <AuthCard icon={ShieldCheck} eyebrow="SECURE WORKSPACE" title="Welcome back" footer={<>New to ResilMap? <a href="#register">Create an account</a></>}>
    <p className="auth-intro">Sign in to explore infrastructure risk and resilience insights.</p><Message>{errorText}</Message>
    <form onSubmit={submit}>
      <label>Email address<input type="email" name="email" autoComplete="email" placeholder="you@example.com" required maxLength={320}/></label>
      <PasswordInput label="Password" autoComplete="current-password" required minLength={1} value={password} onChange={(event) => setPassword(event.target.value)}/>
      <div className="auth-form-options"><label className="auth-checkbox"><input type="checkbox" name="remember_me"/> Remember me</label><a href="#forgot-password">Forgot password?</a></div>
      <button className="welcome-primary auth-submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'} <ArrowRight size={17}/></button>
    </form><div className="auth-divider"><span>or</span></div><GoogleButton/>
  </AuthCard>;
}

export function RegisterPage() {
  const { register } = useAuth();
  const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  const [password, setPassword] = useState(''); const [confirm, setConfirm] = useState('');
  async function submit(event) {
    event.preventDefault(); setError('');
    if (password !== confirm) { setError('Your passwords do not match.'); return; }
    setBusy(true); const data = new FormData(event.currentTarget);
    try { await register({ full_name: data.get('full_name'), email: data.get('email'), password }); window.location.hash = 'dashboard'; }
    catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  return <AuthCard icon={ShieldCheck} eyebrow="CREATE YOUR ACCOUNT" title="Join ResilMap" footer={<>Already registered? <a href="#login">Sign in</a></>}>
    <p className="auth-intro">Create an account to continue to the ResilMap workspace.</p><Message>{error}</Message>
    <form onSubmit={submit}>
      <label>Full name<input name="full_name" autoComplete="name" placeholder="Your name" required maxLength={160}/></label>
      <label>Email address<input type="email" name="email" autoComplete="email" placeholder="you@example.com" required maxLength={320}/></label>
      <PasswordInput label="Password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)}/>
      <PasswordInput label="Confirm password" name="confirm_password" autoComplete="new-password" value={confirm} onChange={(event) => setConfirm(event.target.value)}/>
      <small className="auth-hint">Use at least 12 characters, including a letter and a number.</small>
      <button className="welcome-primary auth-submit" disabled={busy}>{busy ? 'Creating account…' : 'Create account'} <ArrowRight size={17}/></button>
    </form><div className="auth-divider"><span>or</span></div><GoogleButton label="Register with Google"/>
  </AuthCard>;
}

export function ForgotPasswordPage() {
  const [email, setEmail] = useState(''); const [error, setError] = useState(''); const [message, setMessage] = useState(''); const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault(); setError(''); setMessage(''); setBusy(true);
    try { const result = await authForgotPassword(email); setMessage(result.email_delivery_configured ? result.message : 'Password reset email is not configured on this server yet, so no email was sent.'); }
    catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  return <AuthCard icon={Mail} eyebrow="ACCOUNT RECOVERY" title="Reset your password" footer={<a href="#login">Return to sign in</a>}>
    <p className="auth-intro">Enter your account email. If reset delivery is configured, we’ll send a secure link.</p><Message>{error}</Message><Message tone="success">{message}</Message>
    <form onSubmit={submit}><label>Email address<input type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required/></label><button className="welcome-primary auth-submit" disabled={busy}>{busy ? 'Sending…' : 'Send reset link'} <ArrowRight size={17}/></button></form>
  </AuthCard>;
}

export function ResetPasswordPage() {
  const token = new URLSearchParams(window.location.hash.split('?')[1] || '').get('token') || '';
  const [password, setPassword] = useState(''); const [confirm, setConfirm] = useState(''); const [error, setError] = useState(''); const [message, setMessage] = useState(''); const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault(); setError(''); setMessage('');
    if (!token) { setError('This password reset link is missing its token.'); return; }
    if (password !== confirm) { setError('Your passwords do not match.'); return; }
    setBusy(true); try { const result = await authResetPassword(token, password); setMessage(result.message); }
    catch (cause) { setError(cause.message); }
    finally { setBusy(false); }
  }
  return <AuthCard icon={KeyRound} eyebrow="SECURE ACCOUNT" title="Choose a new password" footer={<a href="#login">Return to sign in</a>}>
    <p className="auth-intro">Set a new password to secure your ResilMap account.</p><Message>{error}</Message><Message tone="success">{message}</Message>
    <form onSubmit={submit}><PasswordInput label="New password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)}/><PasswordInput label="Confirm new password" name="confirm_password" autoComplete="new-password" value={confirm} onChange={(event) => setConfirm(event.target.value)}/><small className="auth-hint">Use at least 12 characters, including a letter and a number.</small><button className="welcome-primary auth-submit" disabled={busy}>{busy ? 'Updating…' : 'Update password'} <ArrowRight size={17}/></button></form>
  </AuthCard>;
}

export function AuthLoadingPage() {
  return <main className="auth-loading"><div className="demo-login-icon"><Globe2 size={24}/></div><p>Restoring your secure ResilMap session…</p></main>;
}
