import { useState } from 'react';
import {
  MIN_PASSWORD,
  isValidEmail,
  login,
  register,
  resendCode,
  verifyCode,
} from '../../utils/auth';

const FULL = { width: '100%', marginTop: 12 };

function Profile({ user, onLogout, onContinue }) {
  return (
    <section className="view active" aria-label="Account">
      <h1>Your account</h1>
      <p className="subtitle">
        Signed in as <strong>{user.email}</strong> ·{' '}
        {user.role === 'admin' ? 'City hall account' : 'Citizen account'}
      </p>
      <div className="surface" style={{ maxWidth: 560 }}>
        <button type="button" className="primary" style={FULL} onClick={onContinue}>
          Go to My alerts
        </button>
        <button type="button" className="secondary" style={FULL} onClick={onLogout}>
          Sign out
        </button>
      </div>
    </section>
  );
}

export default function LoginView({ user, onLogin, onLogout, onContinue, showToast }) {
  const [mode, setMode] = useState('register'); // login | register | code
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [accountType, setAccountType] = useState('citizen');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  if (user) return <Profile user={user} onLogout={onLogout} onContinue={onContinue} />;

  const switchMode = (next) => {
    setMode(next);
    setError('');
  };

  const run = async (action) => {
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (err) {
      setError(err.message || 'Something went wrong.');
    } finally {
      setBusy(false);
    }
  };

  const handleRegister = (event) => {
    event.preventDefault();
    if (!isValidEmail(email)) return setError('Enter a valid email address.');
    if (password.length < MIN_PASSWORD) {
      return setError(`The password needs at least ${MIN_PASSWORD} characters.`);
    }
    return run(async () => {
      await register({
        email: email.trim(),
        password,
        account_type: accountType,
      });
      setCode('');
      setMode('code');
      showToast?.('We sent a 6-digit code to your email.');
    });
  };

  const handleLogin = (event) => {
    event.preventDefault();
    if (!isValidEmail(email) || !password) return setError('Enter your email and password.');
    return run(async () => {
      try {
        const session = await login(email.trim(), password);
        onLogin(session.user, session.token);
      } catch (err) {
        if (err.status === 403) {
          // Account exists but the email was never confirmed: send a fresh code.
          await resendCode(email.trim()).catch(() => {});
          setCode('');
          setMode('code');
          showToast?.('Confirm your email first. We sent you a new code.');
          return;
        }
        throw err;
      }
    });
  };

  const handleVerify = (event) => {
    event.preventDefault();
    if (!/^\d{6}$/.test(code.trim())) return setError('Enter the 6-digit code.');
    return run(async () => {
      const session = await verifyCode(email.trim(), code.trim());
      onLogin(session.user, session.token);
    });
  };

  const handleResend = () =>
    run(async () => {
      await resendCode(email.trim());
      showToast?.('A new code is on its way.');
    });

  if (mode === 'code') {
    return (
      <section className="view active" aria-label="Confirm your email">
        <h1>Confirm your email</h1>
        <p className="subtitle">
          We sent a 6-digit code to <strong>{email}</strong>. It is valid for 10 minutes.
        </p>
        <form className="surface" style={{ maxWidth: 560 }} onSubmit={handleVerify} noValidate>
          <label htmlFor="authCode">Confirmation code</label>
          <input
            id="authCode"
            className="field"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            placeholder="123456"
            value={code}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
          />
          {error && <p className="fine" role="alert">{error}</p>}
          <button type="submit" className="primary" style={FULL} disabled={busy}>
            {busy ? 'Checking…' : 'Confirm'}
          </button>
          <button
            type="button"
            className="secondary"
            style={FULL}
            disabled={busy}
            onClick={handleResend}
          >
            Send a new code
          </button>
          <button type="button" className="secondary" style={FULL} onClick={() => switchMode('login')}>
            Back
          </button>
        </form>
      </section>
    );
  }

  const isRegister = mode === 'register';
  return (
    <section className="view active" aria-label={isRegister ? 'Create an account' : 'Sign in'}>
      <h1>{isRegister ? 'Create an account' : 'Sign in'}</h1>
      <form
        className="surface"
        style={{ maxWidth: 560 }}
        onSubmit={isRegister ? handleRegister : handleLogin}
        noValidate
      >
        {isRegister && (
          <>
            <label htmlFor="authType">I am a</label>
            <select
              id="authType"
              className="field"
              value={accountType}
              onChange={(e) => setAccountType(e.target.value)}
            >
              <option value="citizen">Citizen</option>
              <option value="city_hall">City hall / sector hall employee</option>
            </select>
          </>
        )}

        <label htmlFor="authEmail">Email</label>
        <input
          id="authEmail"
          className="field"
          type="email"
          autoComplete="email"
          placeholder="name@example.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />

        <label htmlFor="authPassword">
          {isRegister ? `Password (at least ${MIN_PASSWORD} characters)` : 'Password'}
        </label>
        <input
          id="authPassword"
          className="field"
          type="password"
          autoComplete={isRegister ? 'new-password' : 'current-password'}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />

        {error && <p className="fine" role="alert">{error}</p>}
        <button type="submit" className="primary" style={FULL} disabled={busy}>
          {busy ? 'Please wait…' : isRegister ? 'Create account' : 'Sign in'}
        </button>
        <button
          type="button"
          className="secondary"
          style={FULL}
          onClick={() => switchMode(isRegister ? 'login' : 'register')}
        >
          {isRegister ? 'I already have an account' : 'Create an account'}
        </button>
      </form>
    </section>
  );
}