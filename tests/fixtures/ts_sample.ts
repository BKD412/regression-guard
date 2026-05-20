// Fixture: a small TypeScript module exercising functions, classes, interfaces, arrows.

export interface UserRecord {
  id: string;
  email: string;
}

export type Token = { value: string; expiresAt: number };

export function sumFirstN(n: number): number {
  let total = 0;
  for (let i = 0; i < n; i += 1) {
    total += i;
  }
  return total;
}

export const greet = (name: string): string => `hello ${name}`;

export class AuthService {
  constructor(private store: { check: (u: string, p: string) => boolean }) {}

  login(user: string, password: string): boolean {
    return this.store.check(user, password);
  }

  static normalize(value: string): string {
    return value.trim().toLowerCase();
  }
}
