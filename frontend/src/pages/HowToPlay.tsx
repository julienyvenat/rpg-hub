import {useEffect} from 'react';
import {Link} from 'react-router-dom';
// PRS-9 : « Comment jouer », lisible en une minute, sans compte, en français (/comment-jouer) et en anglais (/how-to-play).
const TEXT = {
  fr: {title: 'Comment jouer', lead: 'Une minute pour tout comprendre avant votre première partie.', back: 'Retour à l’accueil', other: ['English', '/how-to-play'], sections: [
    ['Un jeu de rôle, c’est quoi ?', 'Une histoire racontée à plusieurs. Chaque joueur incarne un personnage et dit ce qu’il fait ; il n’y a pas de bonne réponse, seulement des choix et leurs conséquences.'],
    ['Le rôle du MJ', 'Le maître du jeu, humain ou IA, décrit le monde, joue les autres personnages et arbitre les règles. Vous lui dites ce que vous tentez, il vous dit ce qui se passe.'],
    ['Lancer un dé', 'Quand le résultat est incertain, le MJ demande un jet. Choisissez « Dés de la table » pour un tirage à l’écran, ou « Vrais dés » pour saisir votre propre résultat, puis touchez « Lancer ». Plus c’est haut, mieux c’est.'],
    ['Où trouver sa fiche', 'Votre fiche résume votre personnage : points de vie, caractéristiques, sorts et objets. À la table, ouvrez l’onglet « Fiche » ; hors partie, le lien « Personnages » du hub les rassemble toutes.'],
  ], tip: 'Pendant votre première séance, des bulles d’aide montrent chaque bouton au bon moment. Vous pouvez les couper à tout instant, et les rallumer dans le menu « Effets » de la table.'},
  en: {title: 'How to play', lead: 'One minute to understand everything before your first game.', back: 'Back to home', other: ['Français', '/comment-jouer'], sections: [
    ['What is a role-playing game?', 'A story told together. Each player plays a character and says what they do; there is no right answer, only choices and their consequences.'],
    ['What the GM does', 'The game master, human or AI, describes the world, plays the other characters and applies the rules. You say what you try, they tell you what happens.'],
    ['Rolling a die', 'When the outcome is uncertain, the GM asks for a roll. Choose « Dés de la table » for an on-screen roll, or « Vrais dés » to type your own result, then tap « Lancer ». The higher, the better.'],
    ['Where to find your sheet', 'Your sheet sums up your character: hit points, abilities, spells and items. At the table, open the « Fiche » tab; outside a game, the hub’s « Personnages » link lists them all.'],
  ], tip: 'During your first session, help bubbles point out each button when it matters. You can turn them off at any time, and back on in the table’s « Effets » menu.'},
};
export default function HowToPlay({lang}: {lang: 'fr' | 'en'}) {
  const t = TEXT[lang];
  useEffect(() => {const previous = document.documentElement.lang; document.documentElement.lang = lang; return () => {document.documentElement.lang = previous;};}, [lang]);
  return <article className="how-to-play panel" lang={lang}><p className="eyebrow"><Link to={t.other[1]} hrefLang={lang === 'fr' ? 'en' : 'fr'}>{t.other[0]}</Link></p><h1>{t.title}</h1><p>{t.lead}</p>{t.sections.map(([title, body]) => <section key={title}><h2>{title}</h2><p>{body}</p></section>)}<p className="notice">{t.tip}</p><Link className="button secondary" to="/">{t.back}</Link></article>;
}
