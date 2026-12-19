import {test, expect, type Page} from '@playwright/test';
const password = 'A-private-long-password';
async function login(page: Page, username: string) {
  await page.goto('/login'); await page.getByLabel('Identifiant', {exact: true}).fill(username);
  await page.getByLabel('Mot de passe', {exact: true}).fill(password);
  await page.getByRole('button', {name: 'Se connecter', exact: true}).click();
  await expect(page.getByRole('heading', {name: `Bonjour, ${username}.`})).toBeVisible();
}
async function fit(page: Page) { expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true); }
test('two accounts at 390px: campaign, character, lobby, journal, CSRF and isolation', async ({browser}) => {
  const gmContext = await browser.newContext({viewport: {width: 390, height: 844}});
  const playerContext = await browser.newContext({viewport: {width: 390, height: 844}});
  const gm = await gmContext.newPage(); const player = await playerContext.newPage();
  const errors: string[] = []; const foreignRequests: string[] = [];
  for (const page of [gm, player]) {
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => {if (message.type() === 'error') errors.push(message.text());});
    page.on('request', request => {if (!request.url().startsWith('http://127.0.0.1:8765/')) foreignRequests.push(request.url());});
  }
  await login(gm, 'admin'); await fit(gm);
  await expect(gm.getByRole('link', {name: 'Personnages', exact: true})).toHaveAttribute('href', 'https://characters.jdr.yvenat.eu');
  await expect(gm.getByRole('link', {name: 'Règles', exact: true})).toHaveAttribute('href', 'https://rules.jdr.yvenat.eu');
  await gm.getByLabel('Nom de la campagne').fill('La porte des brumes');
  await gm.getByLabel('Univers', {exact: true}).selectOption({label:'Monde de démonstration'});
  await gm.getByRole('button', {name: 'Créer une campagne'}).click();
  await expect(gm.getByRole('heading', {name: 'La porte des brumes'})).toBeVisible();
  const campaignURL = gm.url(); await fit(gm);
  await gm.getByRole('button', {name: 'Créer une invitation'}).click();
  const invitation = await gm.getByLabel("Code d'invitation créé", {exact: true}).inputValue();
  await login(player, 'alice');
  await player.getByLabel("Code d'invitation", {exact: true}).fill(invitation);
  await player.getByRole('button', {name: "Accepter l'invitation"}).click();
  await expect(player.getByRole('heading', {name: 'La porte des brumes'})).toBeVisible();
  await player.getByLabel('Votre personnage', {exact: true}).selectOption({label:'Alix'});
  await player.getByRole('button', {name: 'Associer le personnage'}).click();
  await expect(player.getByText('Action effectuée.', {exact: true})).toBeVisible();
  await gm.getByLabel('Nom de la session').fill('Le premier soir');
  await gm.getByLabel('Date et heure locale').fill('2026-10-15T19:00');
  await gm.getByRole('button', {name: 'Planifier', exact: true}).click();
  await gm.getByRole('link', {name: 'Entrer dans le lobby →'}).click();
  await expect(gm.getByRole('heading', {name: 'Le premier soir'})).toBeVisible();
  const lobbyURL = gm.url();
  await gm.getByRole('button', {name: 'Ouvrir le lobby'}).click();
  await expect(gm.getByRole('button', {name: 'Démarrer la session'})).toBeVisible();
  await player.goto(lobbyURL);
  await player.getByLabel('Votre personnage', {exact: true}).selectOption({label:'Alix'});
  await player.getByRole('button', {name: 'Signaler ma présence'}).click();
  await expect(player.getByText('Votre présence est actualisée automatiquement.')).toBeVisible(); await fit(player);
  await gm.getByRole('button', {name: 'Démarrer la session'}).click();
  await expect(gm.getByRole('link', {name: 'Ouvrir la table de jeu →'})).toBeVisible();
  await gm.getByRole('link', {name: 'Consulter le journal'}).click();
  await gm.getByLabel('Texte', {exact: true}).fill('Les brumes se lèvent.');
  await gm.getByRole('button', {name: 'Ajouter au journal'}).click();
  await expect(gm.getByText('Les brumes se lèvent.', {exact: true})).toBeVisible();
  await gm.getByLabel('Texte', {exact: true}).fill('Secret du maître de jeu');
  await gm.getByRole('combobox', {name: /^Visibilité/}).selectOption('gm');
  await gm.getByRole('button', {name: 'Ajouter au journal'}).click();
  await expect(gm.getByText('Secret du maître de jeu', {exact: true})).toBeVisible();
  await player.goto(gm.url());
  await expect(player.getByText('Les brumes se lèvent.', {exact: true})).toBeVisible();
  await expect(player.getByText('Secret du maître de jeu', {exact: true})).toHaveCount(0);
  await expect(player.getByRole('button', {name: 'Ajouter au journal'})).toHaveCount(0); await fit(player);
  const journalAPI = new URL(gm.url()).pathname.replace(/\/journal$/, '/journal');
  const exportResponse = await player.request.get('/api/v1'+journalAPI+'.md');
  expect(await exportResponse.text()).not.toContain('Secret du maître de jeu');
  const rejected = await gm.request.post('/api/v1'+journalAPI, {headers: {Origin: 'http://127.0.0.1:8765'}, data: {event_id: crypto.randomUUID(), type: 'message', text: 'CSRF bypass'}});
  expect(rejected.status()).toBe(403);
  for (const page of [gm, player]) expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
  await player.getByRole('button', {name: 'Déconnexion'}).click();
  await expect(player.getByRole('heading', {name: 'Retrouvez votre table.'})).toBeVisible();
  // Keyboard navigation and narrow viewport remain usable after returning to the campaign.
  await gm.goto(campaignURL); await gm.keyboard.press('Tab'); await fit(gm);
  await gm.screenshot({path: '/tmp/rpg-hub-frontend-390.png', fullPage: true});
  expect(errors).toEqual([]); expect(foreignRequests).toEqual([]);
  await gmContext.close(); await playerContext.close();
});

test('account invitation is consumed through registration and removed from the URL', async ({browser}) => {
  const adminContext = await browser.newContext(); const visitorContext = await browser.newContext({viewport: {width: 390, height: 844}});
  const admin = await adminContext.newPage(); const visitor = await visitorContext.newPage();
  const errors: string[] = []; visitor.on('pageerror', error => errors.push(error.message));
  visitor.on('console', message => {if (message.type() === 'error') errors.push(message.text());});
  await login(admin, 'admin');
  const me = await (await admin.request.get('/api/v1/auth/me')).json();
  const response = await admin.request.post('/api/v1/admin/account-invitations', {headers: {Origin: 'http://127.0.0.1:8765', 'X-CSRF-Token': me.csrf_token}});
  expect(response.status()).toBe(201); const invitation = (await response.json()).token;
  await visitor.goto('/register?invitation='+invitation);
  await expect(visitor.getByLabel('Invitation', {exact: true})).toHaveValue(invitation);
  await expect(visitor).toHaveURL(/\/register$/);
  await visitor.getByLabel('Identifiant', {exact: true}).fill('bob');
  await visitor.getByLabel('Mot de passe · 12 caractères minimum', {exact: true}).fill(password);
  await visitor.getByRole('button', {name: 'Créer le compte'}).click();
  await expect(visitor.getByRole('heading', {name: 'Retrouvez votre table.'})).toBeVisible();
  await login(visitor, 'bob'); await fit(visitor);
  expect(errors).toEqual([]);
  await adminContext.close(); await visitorContext.close();
});

test('adventure creation selects a named universe and derives its edition', async ({page}) => {
  await login(page, 'admin');
  await page.getByLabel('Nom de la campagne').fill('Aventure guidée');
  await expect(page.locator('input[name="universe"], input[name="edition"]:not([type=hidden])')).toHaveCount(0);
  await page.getByLabel('Univers', {exact:true}).selectOption({label:'Monde de démonstration'});
  await expect(page.getByText('Règles : D&D 5e · SRD 5.2.1')).toBeVisible();
  await page.getByRole('button', {name:'Actualiser les choix'}).click();
  await expect(page.getByLabel('Univers', {exact:true})).toHaveValue('');
  await page.getByLabel('Univers', {exact:true}).selectOption({label:'Monde de démonstration'});
  await page.getByLabel('Maître de jeu').selectOption('ai');
  const submitted = page.waitForRequest(request=>request.method()==='POST' && new URL(request.url()).pathname==='/api/v1/campaigns');
  await page.getByRole('button',{name:'Créer une campagne'}).click();
  expect((await submitted).postDataJSON()).toMatchObject({universe_ref:'codex:universe/demo',edition_id:'dnd5e-srd-5.2.1',gm_type:'ai'});
  await expect(page.getByRole('heading',{name:'Aventure guidée'})).toBeVisible();
  await fit(page);
});

async function launchGame(page: Page, scenario: string) {
  await page.goto('/play/new');
  await page.getByRole('button', {name: /Monde de démonstration/}).click();
  await page.getByRole('button', {name: new RegExp(scenario)}).click();
  await page.getByRole('button', {name: /MJ IA/}).click();
  await page.getByRole('button', {name: 'Démarrer la partie'}).click();
  await expect(page.getByText("Salon de l'hôte")).toBeVisible({timeout: 20000});
  return page.url();
}

test('host attaches the TV by its code at 390px, sees it and detaches it', async ({page}) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  await login(page, 'admin'); await launchGame(page, 'Crypte');
  await expect(page.getByRole('link', {name: 'https://table.jdr.yvenat.eu/tv'})).toBeVisible();
  await expect(page.getByText('Aucune télé rattachée.')).toBeVisible();
  const code = page.getByLabel('Code affiché sur la télé');
  await code.fill('ZZZZZZ'); await page.getByRole('button', {name: 'Connecter'}).click();
  await expect(page.getByText('Code inconnu ou expiré : vérifiez le code affiché sur la télé.')).toBeVisible();
  await code.fill('4f7k2m'); await page.getByRole('button', {name: 'Connecter'}).click();
  await expect(page.getByText('Télé 1', {exact: true})).toBeVisible({timeout: 15000});
  await expect(page.getByText(/pas encore vue/)).toBeVisible(); await fit(page);
  const detach = page.getByRole('button', {name: 'Détacher'});
  expect((await detach.boundingBox())!.height).toBeGreaterThanOrEqual(40);
  await detach.click();
  await expect(page.getByText('Aucune télé rattachée.')).toBeVisible({timeout: 15000});
  await expect(page.getByText('Télé 1', {exact: true})).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('the TV QR code leads the host, through the login, to attach it to a game', async ({browser}) => {
  const context = await browser.newContext({viewport: {width: 390, height: 844}}); const page = await context.newPage();
  await page.goto('/tv/q9tv3p');
  await expect(page).toHaveURL(/\/login\?next=%2Ftv%2Fq9tv3p$/);
  await page.getByLabel('Identifiant', {exact: true}).fill('admin');
  await page.getByLabel('Mot de passe', {exact: true}).fill(password);
  await page.getByRole('button', {name: 'Se connecter', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'Rattacher la télé'})).toBeVisible();
  await expect(page.getByText('Télé · code Q9TV3P')).toBeVisible(); await fit(page);
  const one = page.getByRole('button', {name: /^Rattacher la télé à « /});
  if (await one.count()) await one.click();
  else {await page.getByRole('radio').first().check(); await page.getByRole('button', {name: 'Rattacher la télé'}).click();}
  await expect(page.getByText("Salon de l'hôte")).toBeVisible({timeout: 20000});
  await expect(page).toHaveURL(/\/games\/[0-9a-f-]{36}$/);
  await expect(page.getByText('Télé 1', {exact: true})).toBeVisible({timeout: 15000});
  await context.close();
});

test('a player creates a character from « Rejoindre », comes back preselected, then joins another game with a scenario pregen', async ({browser}) => {
  const host = await (await browser.newContext({viewport: {width: 390, height: 844}})).newPage();
  const playerContext = await browser.newContext({viewport: {width: 390, height: 844}}); const player = await playerContext.newPage();
  const errors: string[] = []; player.on('pageerror', error => errors.push(error.message));
  await login(host, 'admin'); await login(player, 'alice');
  async function join() {
    await launchGame(host, 'Crypte');
    await player.goto(await host.getByLabel("Lien d'invitation").inputValue());
    await expect(player.getByText('Rejoindre la partie')).toBeVisible({timeout: 20000});
    expect(player.url()).toMatch(/\/games\/[0-9a-f-]{36}\/seat$/);
    await expect(player.getByText('Garde du phare, ne recule jamais.')).toBeVisible({timeout: 20000});
    await expect(player.getByText(/Brunhild/)).toHaveCount(0); // le scénario a ses prêts-à-jouer : pas de liste fixe
    return player.url();
  }
  const seatURL = await join();
  // Création pas à pas ou en une phrase : rpg-characters reçoit la campagne et le chemin de retour (PRS-10).
  const ways: [RegExp, string][] = [[/Créer un nouveau personnage pas à pas|Create a new character step by step/, '/characters/new'],
    [/Décris ton personnage en une phrase|Describe your character in one sentence/, '/characters/describe']];
  for (const [name, path] of ways) {
    const link = player.getByRole('link', {name});
    expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(40);
    const url = new URL((await link.getAttribute('href'))!);
    expect(url.origin + url.pathname).toBe('https://characters.jdr.yvenat.eu' + path);
    expect(url.searchParams.get('return_to')).toBe(new URL(seatURL).pathname);
    expect(url.searchParams.get('universe_ref')).toBe('codex:universe/demo');
    expect(url.searchParams.get('edition_id')).toBe('dnd5e-srd-5.2.1');
    expect(url.searchParams.get('campaign_ref')).toMatch(/^campaign\//);
  }
  // rpg-characters simulé : après création, retour sur return_to avec ?character=.
  const lyra = 'characters:character/00000000-0000-4000-8000-0000000000af';
  // Étape portrait d'un prêt-à-jouer (R-5) : consigne préremplie, retour sur le siège avec la fiche du joueur.
  const prompts: string[] = [];
  await playerContext.route('https://characters.jdr.yvenat.eu/**', route => {
    const url = new URL(route.request().url()); const step = url.pathname.match(/^\/characters\/([0-9a-f-]{36})\/portrait-step$/);
    if (step) prompts.push(url.searchParams.get('prompt')!);
    return route.fulfill({status: 303, headers: {Location: new URL(seatURL).origin + url.searchParams.get('return_to')! + '?character='
      + encodeURIComponent(step ? 'characters:character/' + step[1] : lyra)}});
  });
  for (const [name] of ways) {
    await player.goto(seatURL); await expect(player.getByLabel(/^Kael/)).toBeVisible({timeout: 20000});
    await expect(player.getByLabel(/^Lyra/)).not.toBeChecked();
    await player.getByRole('link', {name}).click();
    await expect(player).toHaveURL(seatURL + '?character=' + encodeURIComponent(lyra));
    await expect(player.getByLabel(/^Lyra/)).toBeChecked({timeout: 20000});
    await expect(player.getByLabel(/^Kael/)).not.toBeChecked();
  }
  await player.getByRole('button', {name: 'Je suis prêt'}).click();
  await expect(player.getByText("Vous êtes prêt. La table s'ouvrira quand l'hôte démarrera la partie.")).toBeVisible({timeout: 20000});
  await expect(player).toHaveURL(seatURL); await expect(player.getByLabel(/^Lyra/)).toBeChecked(); await fit(player);
  await expect(host.getByText('Prêt', {exact: true})).toBeVisible({timeout: 15000});
  // Une autre partie : le prêt-à-jouer du scénario, créé au nom d'Alice.
  const pregenSeat = await join();
  await player.getByLabel(/Prêt-à-jouer : Ysolde/).check();
  await player.getByRole('button', {name: 'Je suis prêt'}).click();
  await expect(player.getByText("Vous êtes prêt. La table s'ouvrira quand l'hôte démarrera la partie.")).toBeVisible({timeout: 20000});
  await expect(player.getByLabel(/^Ysolde/)).toBeChecked(); await fit(player);
  expect(prompts).toEqual(['Naine en armure, lanterne à la main']);
  expect(player.url().startsWith(pregenSeat + '?character=characters%3Acharacter%2F')).toBe(true);
  await expect(host.getByText(/^characters:character\//)).toBeVisible({timeout: 15000});
  expect(errors).toEqual([]);
  await playerContext.close();
});
