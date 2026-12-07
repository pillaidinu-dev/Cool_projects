import jwt from 'jsonwebtoken';

const DEV_JWT_SECRET = 'dev-secret-change-me';

// In production, refuse to start without a real secret: falling back to the
// publicly known dev secret would let anyone forge a token for any user.
if (
  process.env.NODE_ENV === 'production' &&
  (!process.env.JWT_SECRET || process.env.JWT_SECRET === DEV_JWT_SECRET)
) {
  console.error(
    'FATAL: JWT_SECRET must be set to a strong random value when NODE_ENV=production ' +
      '(e.g. `openssl rand -hex 32`). Refusing to start.'
  );
  process.exit(1);
}

export const JWT_SECRET = process.env.JWT_SECRET || DEV_JWT_SECRET;

export function signToken(user) {
  return jwt.sign({ sub: user.id, email: user.email }, JWT_SECRET, { expiresIn: '30d' });
}

export function requireAuth(req, res, next) {
  const header = req.headers.authorization || '';
  const token = header.startsWith('Bearer ') ? header.slice(7) : null;
  if (!token) return res.status(401).json({ error: 'Missing auth token' });
  try {
    const payload = jwt.verify(token, JWT_SECRET);
    req.userId = payload.sub;
    next();
  } catch {
    return res.status(401).json({ error: 'Invalid or expired token' });
  }
}
