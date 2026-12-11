import { useEffect, useRef, useState } from 'react';

export default function AuthModal({ onClose, onSubmit }) {
  const [mode, setMode] = useState('signin');
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const emailRef = useRef(null);

  const isSignUp = mode === 'signup';

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    const timer = setTimeout(() => emailRef.current?.focus(), 30);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      clearTimeout(timer);
    };
  }, [onClose]);

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!email.trim() || !password.trim()) return;
    onSubmit({ mode, name: name.trim(), email: email.trim() });
    setName('');
    setEmail('');
    setPassword('');
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        className="modal surface"
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <strong id="auth-title">{isSignUp ? 'Create an account' : 'Sign in'}</strong>
          <button className="modal-close" onClick={onClose} aria-label="Close authentication dialog">×</button>
        </div>

        <p className="modal-sub">
          {isSignUp
            ? 'Add your details to report plots and manage alerts under your name.'
            : 'Enter your authentication details to report plots and manage alerts.'}
        </p>

        <form onSubmit={handleSubmit}>
          {isSignUp && (
            <>
              <label htmlFor="authName">Full name</label>
              <input
                id="authName"
                className="field"
                type="text"
                autoComplete="name"
                placeholder="e.g. Ana Popescu"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </>
          )}

          <label htmlFor="authEmail">Email</label>
          <input
            id="authEmail"
            ref={emailRef}
            className="field"
            type="email"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />

          <label htmlFor="authPassword">Password</label>
          <input
            id="authPassword"
            className="field"
            type="password"
            autoComplete={isSignUp ? 'new-password' : 'current-password'}
            placeholder="••••••••"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />

          <button className="primary" style={{ width: '100%', marginTop: 16 }} type="submit">
            {isSignUp ? 'Create account' : 'Sign in'}
          </button>
        </form>

        <p className="modal-switch">
          {isSignUp ? 'Already have an account?' : 'New here?'}{' '}
          <button type="button" onClick={() => setMode(isSignUp ? 'signin' : 'signup')}>
            {isSignUp ? 'Sign in' : 'Create an account'}
          </button>
        </p>
      </div>
    </div>
  );
}
