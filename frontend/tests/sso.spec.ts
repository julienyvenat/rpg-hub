import {test, expect} from '@playwright/test';
for (const [service, name, port] of [['characters', 'Personnages', 8766], ['codex', 'Univers', 8767]] as const) {
  test(`hub to ${service}: real backend PKCE session, local logout and login resume`, async ({page}) => {
    const errors: string[] = []; const browserTokens: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => {if (message.type() === 'error') errors.push(message.text());});
    page.on('request', request => {if (request.headers()['authorization'] || request.url().includes('access_token')) browserTokens.push(request.url());});
    await page.goto('/login');
    await page.getByLabel('Identifiant', {exact: true}).fill('admin');
    await page.getByLabel('Mot de passe', {exact: true}).fill('A-private-long-password');
    await page.getByRole('button', {name: 'Se connecter', exact: true}).click();
    await expect(page.getByRole('heading', {name: 'Bonjour, admin.'})).toBeVisible();
    await page.getByRole('link', {name, exact: true}).click();
    await expect(page).toHaveURL(`http://127.0.0.1:${port}/`);
    await page.getByRole('button', {name: 'Se connecter avec RPG Hub'}).click();
    await expect(page.getByRole('heading', {name: 'Connexion '+service})).toBeVisible();
    await page.getByRole('button', {name: 'Continuer / Continue'}).click();
    await expect(page).toHaveURL(`http://127.0.0.1:${port}/`);
    await expect(page.getByText(/Connexion active pour user\//)).toBeVisible();
    const me = await (await page.request.get(`http://127.0.0.1:${port}/auth/me`)).json();
    expect(me.subject).toMatch(/^user\//); expect(me.access_token).toBeUndefined();
    const cookies = await page.context().cookies();
    expect(cookies.find(c => c.name === `rpg-${service}-dev-session`)?.httpOnly).toBe(true);
    expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.getByRole('button', {name: 'Déconnexion locale'}).click();
    await expect(page.getByRole('button', {name: 'Se connecter avec RPG Hub'})).toBeVisible();
    // Revoke the hub cookie and resume the same SSO request after the React login.
    const hubMe = await (await page.request.get('http://127.0.0.1:8765/api/v1/auth/me')).json();
    await page.request.post('http://127.0.0.1:8765/api/v1/auth/logout', {headers: {Origin: 'http://127.0.0.1:8765', 'X-CSRF-Token': hubMe.csrf_token}});
    await page.getByRole('button', {name: 'Se connecter avec RPG Hub'}).click();
    await expect(page).toHaveURL(/127\.0\.0\.1:8765\/login\?next=/);
    await page.getByLabel('Identifiant', {exact: true}).fill('admin');
    await page.getByLabel('Mot de passe', {exact: true}).fill('A-private-long-password');
    await page.getByRole('button', {name: 'Se connecter', exact: true}).click();
    await expect(page.getByRole('heading', {name: 'Connexion '+service})).toBeVisible();
    await page.getByRole('button', {name: 'Continuer / Continue'}).click();
    await expect(page.getByText(/Connexion active pour user\//)).toBeVisible();
    expect(browserTokens).toEqual([]); expect(errors).toEqual([]);
  });
}
