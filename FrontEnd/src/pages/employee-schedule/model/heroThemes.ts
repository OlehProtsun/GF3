import type { CSSProperties } from "react";
import { fluidCollections, fluidSurface, fluidTextures, type HeroThemeMaterial } from "./heroFluidThemes";

export type { HeroThemeMaterial } from "./heroFluidThemes";

export const DEFAULT_HERO_THEME_ID = "default";
export type HeroTheme = Readonly<{
  id: string;
  name: string;
  group: string;
  tone: "light" | "dark";
  texture: string;
  legacyTexture?: number;
  material?: HeroThemeMaterial;
  preview: string;
  style: CSSProperties;
}>;

// IDs are persisted on employee accounts. Preserve the atlas order and never reuse an ID.
const atlas = [
  ["#f9fdff","#aacae9","#e7dafa",5,false,"Північна перлина","Perła północy","Northern pearl"],
  ["#e8fafa","#4593ad","#b3eaf3",7,false,"Льодовик","Lodowiec","Glacier"],
  ["#fbfdf8","#b0cada","#bfe1c5",2,false,"Перший іній","Pierwszy szron","First frost"],
  ["#fffaff","#c4b8e3","#f5d8e6",4,false,"Снігова пудра","Śnieżny puder","Snow powder"],
  ["#cde6ef","#6686b6","#f4d0b1",8,false,"Полярний ранок","Polarny poranek","Polar morning"],
  ["#e2edfb","#8791c3","#edf8fe",5,false,"Небо після снігу","Niebo po śniegu","Sky after snow"],
  ["#e8fdf6","#61b1a9","#cce5f9",6,false,"Морозна м’ята","Mroźna mięta","Frosted mint"],
  ["#f2f4ff","#8eabce","#f1e7c1",3,false,"Крижана слюда","Lodowa mika","Ice mica"],
  ["#f1f3f6","#8c9bac","#dad6ed",4,false,"Дим над снігом","Dym nad śniegiem","Smoke over snow"],
  ["#f7f9fa","#8fa7c9","#efba9e",10,false,"Кришталева мідь","Kryształowa miedź","Crystal copper"],
  ["#e9f4ff","#245fc9","#a6e5f7",1,false,"Сапфіровий шовк","Szafirowy jedwab","Sapphire silk"],
  ["#e9fbff","#28a6d5","#61e3dc",7,false,"Блакить басейну","Błękit basenu","Pool blue"],
  ["#dffcf5","#1d8796","#b8e8d0",6,false,"Морська піна","Morska piana","Sea foam"],
  ["#e2e8eb","#4b7489","#ecd7bb",4,false,"Ранок на Балтиці","Poranek nad Bałtykiem","Baltic morning"],
  ["#dbe5f6","#4a6486","#b5bbdd",2,false,"Джинсовий пил","Dżinsowy pył","Denim dust"],
  ["#162e53","#071024","#388fae",9,true,"Дощ на склі","Deszcz na szybie","Rain on glass"],
  ["#f5fbfb","#689ab0","#ffbc8f",3,false,"Пошта з узбережжя","Kartka znad morza","Postcard from the coast"],
  ["#062a43","#061823","#0a869c",7,true,"Нічний приплив","Nocny przypływ","Night tide"],
  ["#243882","#131737","#9e72ed",10,true,"Ультрамариновий слід","Ultramarynowa smuga","Ultramarine trail"],
  ["#eff1f0","#416fbc","#a4b3ad",11,false,"Синя кераміка","Błękitna ceramika","Blue ceramic"],
  ["#eafff3","#218460","#a6e7c6",1,false,"Смарагдовий відблиск","Szmaragdowy blask","Emerald glint"],
  ["#d9e8dc","#2b694e","#f1d7a1",8,false,"Хвоя з шампанським","Jodła i szampan","Fir and champagne"],
  ["#f1f3df","#8e9e78","#d5c6e0",2,false,"Шавлієвий льон","Szałwiowy len","Sage linen"],
  ["#203d38","#081c1b","#61a597",4,true,"Ліс у тумані","Las we mgle","Forest in fog"],
  ["#f4ffdb","#83a743","#e8c99a",5,false,"Яблуневий сад","Sad jabłoni","Apple orchard"],
  ["#f4ead1","#7b7f4e","#cab688",11,false,"Оливковий камінь","Oliwkowy kamień","Olive stone"],
  ["#edf2c5","#8e9555","#f1bf68",10,false,"Гінкго","Miłorząb","Ginkgo"],
  ["#2d3f25","#1a2215","#b28b4f",3,true,"Мох і бронза","Mech i brąz","Moss and bronze"],
  ["#d9f1e9","#168d74","#bceced",7,false,"Нефритова хвиля","Jadeitowa fala","Jade wave"],
  ["#eaf2ed","#719789","#c1ccdf",6,false,"Евкаліпт","Eukaliptus","Eucalyptus"],
  ["#f4eaff","#9b7ecb","#eed7d5",1,false,"Лавандова вуаль","Lawendowy woal","Lavender veil"],
  ["#24234b","#100e2d","#7168d5",9,true,"Ірисове чорнило","Irysowy atrament","Iris ink"],
  ["#3a215b","#1c152d","#aa70c5",5,true,"Аметистова ніч","Ametystowa noc","Amethyst night"],
  ["#432540","#210e22","#bc5f86",12,true,"Сливовий оксамит","Śliwkowy aksamit","Plum velvet"],
  ["#f3efff","#645ab3","#93d4e4",3,false,"Фіолетовий кришталь","Fioletowy kryształ","Violet crystal"],
  ["#f5eafa","#966aa7","#becee9",6,false,"Гліцинія","Glicynia","Wisteria"],
  ["#f5eaff","#b18ac5","#f9cc7c",8,false,"Фіалка і мед","Fiołek i miód","Violet and honey"],
  ["#e0dfe8","#6c5778","#eabdd2",2,false,"Графітова орхідея","Grafitowa orchidea","Graphite orchid"],
  ["#242145","#161325","#a765e1",10,true,"Ультрафіолетова дуга","Ultrafioletowy łuk","Ultraviolet arc"],
  ["#f5f0f3","#bd9fbd","#d4dfca",11,false,"Пудровий бузок","Pudrowy bez","Powder lilac"],
  ["#fff0f2","#b93b5a","#f6c995",1,false,"Журавлинне сяйво","Żurawinowy blask","Cranberry glow"],
  ["#fff4e9","#ce5d6e","#f7b3b0",6,false,"Помада і перли","Szminka i perły","Lipstick and pearls"],
  ["#541b32","#291322","#d66370",12,true,"Вишневий оксамит","Wiśniowy aksamit","Cherry velvet"],
  ["#fff0f4","#e56fa3","#f3c068",8,false,"Рожевий лимонад","Różowa lemoniada","Pink lemonade"],
  ["#562032","#300e1a","#b17a92",1,true,"Бордовий шовк","Bordowy jedwab","Burgundy silk"],
  ["#520b22","#2d0b23","#d05368",3,true,"Гранатовий кристал","Kryształ granatu","Pomegranate crystal"],
  ["#fff0e5","#ce6756","#efc9b9",7,false,"Коралова гілка","Koralowa gałązka","Coral branch"],
  ["#fff8f1","#b67a85","#dfbac4",2,false,"Камелія","Kamelia","Camellia"],
  ["#fbe3e7","#8979ad","#ffb18a",5,false,"Рожевий світанок","Różowy świt","Rose dawn"],
  ["#52152a","#240b0e","#ff7c58",10,true,"Червоний лак","Czerwony lakier","Red lacquer"],
  ["#fffaec","#caa353","#f4dab4",1,false,"Шампанське","Szampan","Champagne"],
  ["#fffbdc","#d9b21a","#dfef94",6,false,"Лимонний сорбет","Cytrynowy sorbet","Lemon sorbet"],
  ["#fff2d6","#cf862a","#fbd270",10,false,"Бурштиновий промінь","Bursztynowy promień","Amber beam"],
  ["#312414","#171610","#cb9b55",3,true,"Золото в чорнилі","Złoto w atramencie","Gold in ink"],
  ["#fff2e4","#dd8d73","#f8cd7c",5,false,"Персиковий світанок","Brzoskwiniowy świt","Peach dawn"],
  ["#fff8df","#c59332","#e6c59e",2,false,"Айва","Pigwa","Quince"],
  ["#fff0d3","#ca743a","#ffe596",1,false,"Шафрановий шовк","Szafranowy jedwab","Saffron silk"],
  ["#fff1d9","#e47b68","#fac354",8,false,"Ґрейпфрут і мед","Grejpfrut i miód","Grapefruit and honey"],
  ["#fdfaf2","#aaa389","#edd498",11,false,"Біле золото","Białe złoto","White gold"],
  ["#3b261b","#211619","#cc8548",12,true,"Вогник у карамелі","Karmelowa iskra","Caramel spark"],
  ["#f7e6dc","#a85d4d","#d2aa84",2,false,"Теракотова пудра","Terakotowy puder","Terracotta powder"],
  ["#e7d1be","#9e7165","#dfaa88",11,false,"Гончарна глина","Glina garncarska","Pottery clay"],
  ["#fbf2df","#ad9072","#dabd99",7,false,"Дюна","Wydma","Dune"],
  ["#fff6e8","#ccad99","#dfcbac",6,false,"Пісок і світло","Piasek i światło","Sand and light"],
  ["#392c28","#1e191a","#9f7866",12,true,"Какао","Kakao","Cocoa"],
  ["#533226","#271b1b","#b16f51",2,true,"Шкіра і мідь","Skóra i miedź","Leather and copper"],
  ["#f8f6e8","#ada595","#d4b895",3,false,"Кремовий травертин","Kremowy trawertyn","Cream travertine"],
  ["#413128","#221b23","#a97769",4,true,"Каштанова тінь","Kasztanowy cień","Chestnut shade"],
  ["#f0e9e3","#9f8d82","#cbc8c2",11,false,"Теплий бетон","Ciepły beton","Warm concrete"],
  ["#e9d8d0","#91666f","#dca178",8,false,"Рожеві сутінки","Różowy zmierzch","Rose dusk"],
  ["#272b31","#090b0e","#626d7a",12,true,"Чорний онікс","Czarny onyks","Black onyx"],
  ["#f1f4f6","#aeb7bd","#e5e9ec",1,false,"Платиновий ранок","Platynowy poranek","Platinum morning"],
  ["#252c34","#14181c","#7b8e9a",10,true,"Вугілля і сталь","Węgiel i stal","Coal and steel"],
  ["#eeeae6","#938f97","#cfcedf",6,false,"Перламутровий нікель","Perłowy nikiel","Pearl nickel"],
  ["#292e30","#131213","#8b8b88",9,true,"Графітовий дощ","Grafitowy deszcz","Graphite rain"],
  ["#f0f1f4","#8f949b","#dbd7dc",4,false,"Димчасте срібло","Dymne srebro","Smoky silver"],
  ["#e8ebec","#9298a4","#c4c9d0",2,false,"Літографія","Litografia","Lithography"],
  ["#332b36","#18161b","#82687f",4,true,"Чорнослив і сталь","Śliwka i stal","Damson and steel"],
  ["#dde1e6","#737e8b","#e4ebf3",3,false,"Матовий титан","Matowy tytan","Matte titanium"],
  ["#f1f2f3","#636d77","#b6bac0",11,false,"Сніг на асфальті","Śnieg na asfalcie","Snow on asphalt"],
  ["#142c3b","#081b28","#318577",10,true,"Полярне сяйво","Zorza polarna","Northern lights"],
  ["#1e234f","#0f152b","#507acf",9,true,"Неон під льодом","Neon pod lodem","Neon under ice"],
  ["#152a33","#0a1823","#478588",7,true,"Північний фіорд","Północny fiord","Northern fjord"],
  ["#37152e","#1c1120","#a73b5d",5,true,"Рубін у сутінках","Rubin o zmierzchu","Ruby at dusk"],
  ["#382734","#21192b","#ac7758",8,true,"Ніч над пустелею","Noc nad pustynią","Desert night"],
  ["#073239","#052125","#17828a",6,true,"Глибоке море","Głębokie morze","Deep sea"],
  ["#352728","#211919","#a86759",3,true,"Мідна ніч","Miedziana noc","Copper night"],
  ["#151f49","#111425","#7677c0",9,true,"Сузір’я індиго","Gwiazdozbiór indygo","Indigo constellation"],
  ["#203a2d","#0f1c1a","#5d9172",12,true,"Хвойна темрява","Ciemna jodła","Dark fir"],
  ["#362f47","#1b1b29","#a396b0",4,true,"Місяць у диму","Księżyc w dymie","Moon in smoke"],
  ["#f5fbff","#83b6c8","#e9a47e",8,false,"Крига та абрикос","Lód i morela","Ice and apricot"],
  ["#f5fbec","#72aa99","#b4a1dd",5,false,"М’ята з бузком","Mięta i bez","Mint and lilac"],
  ["#e5f5ff","#397ca4","#e8b768",10,false,"Океан і мед","Ocean i miód","Ocean and honey"],
  ["#f5e8ec","#a54a65","#a8d1e8",3,false,"Журавлина під інеєм","Żurawina pod szronem","Frosted cranberry"],
  ["#fff4ee","#b36a80","#a8d7ce",6,false,"Кораловий опал","Koralowy opal","Coral opal"],
  ["#312249","#1a1832","#c99759",8,true,"Фіолетовий і шафран","Fiolet i szafran","Violet and saffron"],
  ["#eef4ee","#82a7a4","#cedbde",11,false,"Мармурова м’ята","Marmurowa mięta","Marble mint"],
  ["#edf0f5","#7a86a1","#d09ea6",2,false,"Сталь і троянда","Stal i róża","Steel and rose"],
  ["#1d204b","#171626","#a866a7",10,true,"Галактична дуга","Galaktyczny łuk","Galactic arc"],
  ["#fbefeb","#b48692","#adc9e8",9,false,"Персик під дощем","Brzoskwinia w deszczu","Peach in the rain"],
] as const;
const groups = [["Крижане світло","Lodowe światło","Ice light"],["Сапфір і море","Szafir i morze","Sapphire and sea"],["Ялина й ботаніка","Jodły i botanika","Fir and botanicals"],["Ірис і ультрафіолет","Irys i ultrafiolet","Iris and ultraviolet"],["Журавлина й пелюстки","Żurawina i płatki","Cranberry and petals"],["Мед і сонце","Miód i słońce","Honey and sun"],["Глина й камінь","Glina i kamień","Clay and stone"],["Срібло й онікс","Srebro i onyks","Silver and onyx"],["Полярні ночі","Noce polarne","Polar nights"],["Дуети й фактури","Duety i faktury","Color duets and textures"]] as const;
type Localized = readonly [uk: string, pl: string, en: string];
type ThemeRow = readonly [center: string, edge: string, accent: string, texture: number, dark: boolean, ...names: Localized];

// Keep the original numbered atlas stable. Append new collections below in persisted ID order.
const editions: readonly { group: Localized; rows: readonly ThemeRow[] }[] = [
  {
    group: ["Майстерня світла","Pracownia światła","Light studio"],
    rows: [
      ["#fff6d8","#deb779","#efd687",13,false,"Айвовий шовк","Pigwowy jedwab","Quince silk"],
      ["#fff6f5","#d8a9b5","#efcbd5",5,false,"Півонова порцеляна","Piwoniowa porcelana","Peony porcelain"],
      ["#e9f4e3","#96b0a5","#c1dfab",13,false,"Складки селадону","Seledynowe fałdy","Celadon folds"],
      ["#fff0df","#d7aa96","#efb899",15,false,"Абрикосова пудра","Morelowy puder","Apricot powder"],
      ["#e1fbff","#8bbdcb","#a9e3cb",7,false,"Відблиски лагуни","Refleksy laguny","Lagoon ripples"],
      ["#f2ebff","#b6a5d0","#ddcfee",15,false,"Бузковий пергамент","Liliowy pergamin","Lilac vellum"],
    ],
  },
  {
    group: ["Після сутінків","Po zmroku","After dusk"],
    rows: [
      ["#15343b","#102133","#317865",14,true,"Чорнильне сяйво","Atramentowa zorza","Aurora ink"],
      ["#4c302b","#271e24","#916041",13,true,"Карбована мідь","Kuta miedź","Hammered copper"],
      ["#302644","#1e1c32","#685c89",9,true,"Фіалковий дощ","Fiołkowy deszcz","Violet rain"],
      ["#183d42","#162c39","#4c7266",12,true,"Павиний оксамит","Pawi aksamit","Peacock velvet"],
      ["#472230","#21161c","#934536",14,true,"Жар під лаком","Żar pod lakierem","Ember lacquer"],
      ["#29282d","#16171e","#7a674c",11,true,"Позолочений обсидіан","Złocony obsydian","Gilded obsidian"],
    ],
  },
];
const entries = [
  ...atlas.map((row, i) => ({ row, group: groups[Math.floor(i / 10)] })),
  ...editions.flatMap(({ group, rows }) => rows.map(row => ({ row, group }))),
];
const numberedThemeCount = entries.length + fluidCollections.reduce((total, collection) => total + collection.rows.length, 0);

const textures = [["","",""],["Шовк","Jedwab","Silk"],["Льон","Len","Linen"],["Призма","Pryzmat","Prism"],["Туман","Mgła","Mist"],["Перламутр","Masa perłowa","Mother of pearl"],["Матове скло","Matowe szkło","Frosted glass"],["Хвилі","Fale","Waves"],["М’який ореол","Miękka poświata","Soft halo"],["Дощове скло","Deszczowe szkło","Rain glass"],["Дуга світла","Łuk światła","Arc of light"],["Мармур","Marmur","Marble"],["Оксамит","Aksamit","Velvet"],["Атласні складки","Atłasowe fałdy","Satin folds"],["Чорнильні шари","Warstwy tuszu","Ink layers"],["Дрібне зерно","Drobne ziarno","Fine grain"]] as const;

export function isHeroThemeId(value: unknown): value is string {
  return typeof value === "string" && (value === DEFAULT_HERO_THEME_ID || (value.length === 3 && /^[0-9]{3}$/.test(value) && Number(value) >= 1 && Number(value) <= numberedThemeCount));
}

function surface(center: string, edge: string, accent: string, texture: number): string {
  const rad = (x: number, y: number, color: string, end = 68) =>
    `radial-gradient(ellipse at ${x}% ${y}%, ${color} 0%, transparent ${end}%)`;
  const line = (angle: number) => `linear-gradient(${angle}deg, ${center} 10%, ${edge} 96%)`;
  const white = "#ffffff";
  switch (texture) {
    case 1: return [`linear-gradient(151deg, transparent 40%, ${white}26 48%, transparent 58%)`, rad(85, 6, accent + "dc"), line(138)].join(", ");
    case 2: return [`repeating-linear-gradient(90deg, transparent 0 3px, ${edge}18 3px 4px)`, `repeating-linear-gradient(0deg, transparent 0 3px, ${white}24 3px 4px)`, rad(77, 89, accent + "b2"), line(140)].join(", ");
    case 3: return [`conic-gradient(from 6deg at 91% 13%, ${white}24, transparent, ${white}25 80deg, transparent 81deg 138deg, ${white}22 139deg, transparent 181deg)`, rad(80, 8, accent + "ca"), line(143)].join(", ");
    case 4: return [rad(33, 83, accent + "ab"), rad(63, 10, center), line(133)].join(", ");
    case 5: return [rad(84, 8, accent + "c8"), rad(34, 46, center), `conic-gradient(from 213deg at 73% 80%, ${edge}, ${center}, ${accent}, ${edge})`].join(", ");
    case 6: return [`linear-gradient(133deg, transparent 48%, ${white}32 58%, ${white}10 68%, transparent 84%)`, rad(87, 30, accent + "ab"), line(120)].join(", ");
    case 7: return [`repeating-radial-gradient(ellipse at 86% 0%, transparent 0 15%, ${white}26 17%, transparent 19% 23%)`, rad(76, 88, accent + "b0"), line(145)].join(", ");
    case 8: return [`radial-gradient(ellipse at 85% 12%, transparent 30%, ${white}34 35%, transparent 42%, ${white}18 49%, transparent 54%)`, rad(82, 8, accent + "db", 58), line(136)].join(", ");
    case 9: return [`radial-gradient(circle at 74% 14%, ${white}7a 1px, transparent 2px)`, `radial-gradient(circle at 91% 58%, ${white}66 1px, transparent 2px)`, `radial-gradient(circle at 79% 81%, ${white}77 1px, transparent 2px)`, rad(86, 4, accent + "a8"), line(154)].join(", ");
    case 10: return [`radial-gradient(ellipse at 86% -10%, transparent 40%, ${white}4a 42%, ${white}18 45%, transparent 49%)`, rad(80, 22, accent + "a5"), line(148)].join(", ");
    case 11: return [`repeating-radial-gradient(ellipse at 114% -29%, transparent 0 16%, ${accent}38 17%, ${white}35 18%, transparent 21% 28%)`, rad(70, 22, accent + "ad"), line(145)].join(", ");
    case 13: return [`linear-gradient(112deg, transparent 17%, ${accent}36 31%, ${white}2a 36%, transparent 44% 64%, ${accent}48 72%, transparent 83%)`, rad(76, 8, accent + "7a", 61), line(148)].join(", ");
    case 14: return [`radial-gradient(ellipse at 92% -45%, transparent 48%, ${accent}ac 56%, ${accent}28 62%, transparent 70%)`, `radial-gradient(ellipse at 70% 144%, transparent 41%, ${accent}64 52%, transparent 65%)`, line(128)].join(", ");
    case 15: return [`repeating-linear-gradient(32deg, transparent 0 2px, ${edge}1f 2px 3px, transparent 3px 6px)`, `repeating-linear-gradient(113deg, transparent 0 4px, ${white}39 4px 5px, transparent 5px 7px)`, rad(78, 28, accent + "ac", 57), line(138)].join(", ");
    default: return [rad(83, 5, accent + "70", 55), rad(29, 33, center + "cc"), line(152)].join(", ");
  }
}

function themeStyle(center: string, edge: string, accent: string, dark: boolean, gradient: string): CSSProperties {
  return {
    "--hero-theme-base": center,
    "--hero-theme-center": center,
    "--hero-theme-edge": edge,
    "--hero-theme-accent": accent,
    "--hero-theme-gradient": gradient,
    "--hero-theme-text": dark ? "#fbfcff" : "#18283d",
    "--hero-theme-muted": dark ? "#f0f3f9" : "#283953",
    "--hero-theme-panel": dark ? "rgb(16 22 33 / 87%)" : "rgb(255 255 255 / 90%)",
    "--hero-theme-stroke": dark ? "rgb(255 255 255 / 35%)" : "rgb(29 51 84 / 20%)",
    "--hero-theme-shine": dark ? "rgb(12 17 26 / 72%)" : "rgb(255 254 251 / 88%)",
  } as CSSProperties;
}

const themeId = (index: number) => String(index).padStart(3, "0");

function buildThemes(locale: "uk" | "pl" | "en"): readonly HeroTheme[] {
  const lang = locale === "uk" ? 0 : locale === "pl" ? 1 : 2;
  const defaultName = ["Синя тема GF", "Niebieski GF", "GF blue"][lang];
  const defaultGroup = ["Стандартна", "Domyślna", "Default"][lang];
  return [{
    id: DEFAULT_HERO_THEME_ID, name: defaultName, group: defaultGroup, tone: "dark", texture: defaultGroup,
    preview: "linear-gradient(140deg, #1d4271, #678fca 58%, #2c698a)", style: {},
  }, ...entries.map(({ row: [center, edge, accent, texture, dark, ...names], group }, index): HeroTheme => {
    const gradient = surface(center, edge, accent, texture);
    return {
      id: themeId(index + 1), name: names[lang], group: group[lang], texture: textures[texture][lang], legacyTexture: texture,
      tone: dark ? "dark" : "light", preview: gradient, style: themeStyle(center, edge, accent, dark, gradient),
    };
  }), ...fluidCollections.flatMap(({ material, group, rows }) => rows.map((row, i): Omit<HeroTheme, "id"> => {
    const [center, edge, accent, detail, angle, dark, ...names] = row;
    const gradient = fluidSurface(material, row, i);
    return {
      name: names[lang], group: group[lang], material, texture: fluidTextures[material][lang],
      tone: dark ? "dark" : "light", preview: gradient,
      style: { ...themeStyle(center, edge, accent, dark, gradient), "--hero-theme-detail": detail, "--hero-theme-angle": angle + "deg" } as CSSProperties,
    };
  })).map((theme, index): HeroTheme => ({ id: themeId(entries.length + index + 1), ...theme }))];
}

const catalogs = { uk: buildThemes("uk"), pl: buildThemes("pl"), en: buildThemes("en") };

export function getHeroThemes(locale?: string): readonly HeroTheme[] {
  return catalogs[locale === "uk" ? "uk" : locale === "pl" ? "pl" : "en"];
}

export function getHeroTheme(id: string, locale?: string): HeroTheme {
  const themes = getHeroThemes(locale);
  return (isHeroThemeId(id) ? themes[Number(id)] : undefined) ?? themes[0];
}
