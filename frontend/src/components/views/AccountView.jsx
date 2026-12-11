import { useState } from 'react';
import { MIN_PASSWORD, isValidEmail, login, register, resendCode, verifyCode } from '../../utils/auth';

// Only chosen when creating an account. The server stores a city hall account as role 'admin'.
const ROLES = [
  { id: 'citizen', label: 'Citizen' },
  { id: 'city_hall', label: 'City hall' },
];

export default function AccountView({ user, onSignIn, onSignOut, showToast }) {
  const [screen, setScreen] = useState('signin'); // 'signin' | 'signup' | 'confirm'
  const [role, setRole] = useState('citizen');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [repeatPassword, setRepeatPassword] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const switchScreen = (next) => {
    setError('');
    setScreen(next);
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

  const handleSignInSubmit = (e) => {
    e.preventDefault();
    const trimmedEmail = email.trim();
    if (!isValidEmail(trimmedEmail)) return setError('Please enter a valid email address.');
    if (!password) return setError('Please enter your password.');
    return run(async () => {
      try {
        const session = await login(trimmedEmail, password);
        setPassword('');
        onSignIn(session.user, session.token);
      } catch (err) {
        if (err.status === 403) {
          // The account exists but the email was never confirmed: send a fresh code.
          await resendCode(trimmedEmail).catch(() => {});
          setCode('');
          setScreen('confirm');
          showToast(`Confirm your email first. We sent a new code to ${trimmedEmail}.`);
          return;
        }
        throw err;
      }
    });
  };

  const handleSignUpSubmit = (e) => {
    e.preventDefault();
    const trimmedEmail = email.trim();
    if (!isValidEmail(trimmedEmail)) return setError('Please enter a valid email address.');
    if (password.length < MIN_PASSWORD) {
      return setError(`Password must be at least ${MIN_PASSWORD} characters.`);
    }
    if (password !== repeatPassword) return setError('Passwords do not match.');
    return run(async () => {
      await register({ email: trimmedEmail, password, account_type: role });
      setCode('');
      setScreen('confirm');
      showToast(`We sent a 6-digit code to ${trimmedEmail}.`);
    });
  };

  const handleConfirmSubmit = (e) => {
    e.preventDefault();
    const digits = code.replace(/\D/g, '');
    if (digits.length !== 6) return setError('Please enter the 6-digit code.');
    return run(async () => {
      const session = await verifyCode(email.trim(), digits);
      setPassword('');
      setRepeatPassword('');
      setCode('');
      setScreen('signin');
      onSignIn(session.user, session.token);
    });
  };

  const handleResendCode = () =>
    run(async () => {
      await resendCode(email.trim());
      setCode('');
      showToast(`A new 6-digit code was sent to ${email.trim()}.`);
    });

  const handleSignOut = () => {
    setPassword('');
    setRepeatPassword('');
    setCode('');
    setError('');
    setScreen('signin');
    onSignOut();
  };

  const roleLabel = user?.role === 'admin' || user?.role === 'city_hall' ? 'City hall' : 'Citizen';
  const displayName = user ? user.email.split('@')[0] : '';

  return (
    <section className="view active view--modal" aria-label="Account">
      <div className="account-wrap" onClick={(e) => e.stopPropagation()}>
        {user ? (
          <div className="surface account-card">
            <h1 className="account-title">Account</h1>
            <div className="account-profile">
              <div className="account-avatar" aria-hidden="true">
                {displayName.charAt(0).toUpperCase() || '?'}
              </div>
              <div className="account-meta">
                <strong>{displayName}</strong>
                <span className="account-email">{user.email}</span>
                <span className="status status-info" style={{ marginTop: 6 }}>{roleLabel}</span>
              </div>
            </div>

            <div className="account-actions">
              <button type="button" className="secondary" onClick={handleSignOut}>
                Sign out
              </button>
            </div>
          </div>
        ) : screen === 'signin' ? (
          <form className="surface account-card" onSubmit={handleSignInSubmit} noValidate>
            <h1 className="account-title">Account</h1>
            <strong>Sign in</strong>

            <label htmlFor="signin-email">Email</label>
            <input
              id="signin-email"
              type="email"
              className="field"
              placeholder="name@example.com"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />

            <label htmlFor="signin-password">Password</label>
            <input
              id="signin-password"
              type="password"
              className="field"
              placeholder="Enter your password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />

            {error && <p className="account-error">{error}</p>}

            <div className="account-actions">
              <button type="submit" className="primary" disabled={busy}>
                {busy ? 'Please wait…' : 'Sign in'}
              </button>
              <button
                type="button"
                className="secondary"
                onClick={() => switchScreen('signup')}
              >
                Create an account
              </button>
            </div>
          </form>
        ) : screen === 'signup' ? (
          <form className="surface account-card" onSubmit={handleSignUpSubmit} noValidate>
            <h1 className="account-title">Account</h1>
            <strong>Create an account</strong>

            <label>Account type</label>
            <div className="segment" role="group" aria-label="Account type">
              {ROLES.map((r) => (
                <button
                  key={r.id}
                  type="button"
                  className={role === r.id ? 'active' : ''}
                  onClick={() => setRole(r.id)}
                >
                  {r.label}
                </button>
              ))}
            </div>

            <label htmlFor="signup-email">Email</label>
            <input
              id="signup-email"
              type="email"
              className="field"
              placeholder="name@example.com"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />

            <label htmlFor="signup-password">Password</label>
            <input
              id="signup-password"
              type="password"
              className="field"
              placeholder={`At least ${MIN_PASSWORD} characters`}
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />

            <label htmlFor="signup-repeat">Repeat password</label>
            <input
              id="signup-repeat"
              type="password"
              className="field"
              placeholder="Repeat your password"
              autoComplete="new-password"
              value={repeatPassword}
              onChange={(e) => setRepeatPassword(e.target.value)}
            />

            {error && <p className="account-error">{error}</p>}

            <div className="account-actions">
              <button type="submit" className="primary" disabled={busy}>
                {busy ? 'Please wait…' : 'Create an account'}
              </button>
              <button
                type="button"
                className="secondary"
                onClick={() => switchScreen('signin')}
              >
                I already have an account
              </button>
            </div>
          </form>
        ) : (
          <form className="surface account-card" onSubmit={handleConfirmSubmit} noValidate>
            <h1 className="account-title">Account</h1>
            <strong>Confirm your email</strong>
            <p className="account-desc">
              We sent a 6-digit code to <b>{email.trim()}</b>. Enter it below.
            </p>

            <label htmlFor="confirm-code">Code</label>
            <input
              id="confirm-code"
              type="text"
              inputMode="numeric"
              maxLength={6}
              className="field code-input"
              placeholder="000000"
              autoComplete="one-time-code"
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
            />

            {error && <p className="account-error">{error}</p>}

            <div className="account-actions">
              <button type="submit" className="primary" disabled={busy}>
                {busy ? 'Checking…' : 'Confirm'}
              </button>
              <div className="account-actions-row">
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={handleResendCode}
                >
                  Send a new code
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => switchScreen('signup')}
                >
                  Back
                </button>
              </div>
            </div>
          </form>
        )}
      </div>
    </section>
  );
}