export type HeroThemeMaterial = "glass" | "lava" | "mercury" | "ink" | "gradient";
type Localized = readonly [uk: string, pl: string, en: string];
type FluidRow = readonly [center: string, edge: string, accent: string, detail: string, angle: number, dark: boolean, ...names: Localized];

// The 50 rows below occupy IDs 113–162. Append future themes; don't reorder IDs.
export const fluidCollections: readonly { material: HeroThemeMaterial; group: Localized; rows: readonly FluidRow[] }[] = [
  {
    material: "glass",
    group: ["Рідке скло","Płynne szkło","Liquid glass"],
    rows: [
      ["#e9f8ff","#8aaec8","#a0d8e6","#f9feff",127,false,"Крижаний кришталь","Lodowy kryształ","Ice crystal"],
      ["#d9f3ea","#82ab9b","#aed9bd","#edfff2",214,false,"Скло з морською м’ятою","Szkło z morską miętą","Sea mint glass"],
      ["#fdeaf0","#c39aa9","#efb8c5","#fef9f8",102,false,"Трояндова лінза","Różowa soczewka","Rose lens"],
      ["#fcedd8","#cda781","#efc592","#fffae9",155,false,"Бурштиновий кришталь","Bursztynowy kryształ","Amber crystal"],
      ["#f4ecff","#aa98c2","#cec1ef","#fdf4ff",239,false,"Бузкова призма","Liliowy pryzmat","Lilac prism"],
      ["#192d47","#0a1525","#37678b","#adf0ff",154,true,"Сапфірова лінза","Szafirowa soczewka","Sapphire lens"],
      ["#133d34","#0a191b","#297a5f","#a4f6c6",67,true,"Зелене пляшкове скло","Szkło butelkowe","Bottle glass"],
      ["#3c393d","#1e2329","#777579","#e8e4de",108,true,"Димчастий кварц","Kwarc dymny","Smoky quartz"],
      ["#532431","#241625","#a45063","#ffc0bc",181,true,"Журавлинне скло","Żurawinowe szkło","Cranberry glass"],
      ["#214454","#0a2939","#438596","#cffdfd",319,true,"Лінза лагуни","Soczewka laguny","Lagoon lens"],
    ],
  },
  {
    material: "lava",
    group: ["Розплавлена лава","Płynna lawa","Molten lava"],
    rows: [
      ["#481c1a","#170c12","#bf3b22","#ffac53",142,true,"Вулканічний жар","Wulkaniczny żar","Volcanic embers"],
      ["#401b31","#1d0f25","#a63d63","#f18cbb",116,true,"Малинова лава","Malinowa lawa","Raspberry lava"],
      ["#52381d","#231910","#ba7528","#ffd77c",220,true,"Розплавлений шафран","Płynny szafran","Molten saffron"],
      ["#341d39","#180d20","#8345aa","#de95ff",185,true,"Фіолетовий розлом","Fioletowa szczelina","Violet fissure"],
      ["#582b22","#25171a","#bd6245","#ffb686",64,true,"Мідний кратер","Miedziany krater","Copper crater"],
      ["#1c373c","#0b151d","#0f7f8e","#7debec",311,true,"Крижана магма","Lodowa magma","Ice magma"],
      ["#332522","#131218","#805343","#f2ac7a",99,true,"Обсидіановий розлом","Obsydianowa szczelina","Obsidian fissure"],
      ["#4c292b","#21131b","#982e42","#ff826f",258,true,"Жар граната","Żar granatu","Pomegranate embers"],
      ["#273725","#121b15","#6a7c31","#dcf27d",340,true,"Сірчаний потік","Siarkowy nurt","Sulfur stream"],
      ["#493045","#231422","#9a506d","#ffd39b",207,true,"Персиковий кратер","Brzoskwiniowy krater","Peach crater"],
    ],
  },
  {
    material: "mercury",
    group: ["Рідкий метал","Płynny metal","Liquid metal"],
    rows: [
      ["#3b434f","#171e29","#8c9cab","#f2fdff",125,true,"Срібна ртуть","Srebrna rtęć","Silver mercury"],
      ["#4e372b","#21171a","#a77050","#ffcf9e",235,true,"Хвиля фосфорної бронзи","Fala brązu fosforowego","Phosphor bronze"],
      ["#10386d","#081e41","#267ee3","#9ff6ff",173,true,"Електричний кобальт","Elektryczny kobalt","Electric cobalt"],
      ["#d9dde1","#979eaa","#b2bcca","#fbffff",61,false,"Платинова фольга","Platynowa folia","Platinum foil"],
      ["#443540","#1e1623","#a2718d","#f0bed5",312,true,"Рожевий паладій","Różowy pallad","Rose palladium"],
      ["#504323","#251d11","#9c8042","#ffeeb3",97,true,"Шампанське золото","Złoto szampańskie","Champagne gold"],
      ["#173b3a","#0c1a20","#527e72","#c9f9e3",280,true,"Титан із патиною","Tytan z patyną","Patinated titanium"],
      ["#242940","#131725","#57658a","#b2bddc",136,true,"Графітова сталь","Stal grafitowa","Graphite steel"],
      ["#d0e7e7","#81a9af","#a6c8c0","#f6fffb",193,false,"Перламутровий сплав","Perłowy stop","Nacre alloy"],
      ["#593026","#271d22","#a9513d","#ffd0ad",16,true,"Червонувата мідь","Czerwonawa miedź","Red copper"],
    ],
  },
  {
    material: "ink",
    group: ["Чорнильні хвилі","Atramentowe fale","Ink waves"],
    rows: [
      ["#262d54","#121527","#525e9b","#788fdf",137,true,"Індиго у воді","Indygo w wodzie","Indigo in water"],
      ["#3d214a","#22132d","#884b82","#c984c6",220,true,"Розлита ожина","Rozlana jeżyna","Blackberry spill"],
      ["#280f20","#160f19","#783951","#ba556b",79,true,"Вишневе чорнило","Wiśniowy atrament","Cherry ink"],
      ["#113f4b","#0e2431","#337b91","#6ebeba",164,true,"Глибока бірюза","Głęboki turkus","Deep teal"],
      ["#31322a","#181b1a","#777344","#aaa565",319,true,"Оливкова туш","Oliwkowy tusz","Olive wash"],
      ["#eadff5","#a39bb9","#c9aed8","#e6c6ed",259,false,"Лавандова акварель","Lawendowa akwarela","Lavender wash"],
      ["#352f49","#181924","#745b86","#a896c9",12,true,"Гліцинія в сутінках","Glicynia po zmierzchu","Dusky wisteria"],
      ["#cce8f1","#82aab9","#9db9d6","#b0dfeb",106,false,"Джинсова акварель","Dżinsowa akwarela","Denim wash"],
      ["#55362b","#2c1f1a","#a9704f","#d5a176",174,true,"Чорнило сепії","Atrament sepiowy","Sepia ink"],
      ["#eaf0d7","#a3b083","#b9c898","#e1e9b4",285,false,"Садова акварель","Ogrodowa akwarela","Garden wash"],
    ],
  },
  {
    material: "gradient",
    group: ["М’які градієнти","Miękkie gradienty","Soft gradients"],
    rows: [
      ["#fff1c8","#d2af8d","#eead96","#fffafd",134,false,"Гуава на світанку","Gujawa o świcie","Guava dawn"],
      ["#daeafb","#95a4d5","#c9b7ec","#fcfbff",108,false,"Шлейф гортензії","Woal hortensji","Hydrangea veil"],
      ["#e4f6d5","#9fbc83","#bfd5a2","#fff3d4",225,false,"М’ята з лаймом","Mięta z limonką","Lime mint"],
      ["#fce5d8","#c79e9b","#eac3b5","#fde5f7",63,false,"Цукрова хмарка","Cukrowa chmurka","Sugar cloud"],
      ["#304662","#1a2941","#577b9d","#86c2e9",285,true,"Літні сутінки","Letni zmierzch","Summer twilight"],
      ["#583344","#321d30","#8f5877","#ec9ea0",187,true,"Сяйво магнолії","Blask magnolii","Magnolia glow"],
      ["#234c43","#142927","#5d8870","#b1d6ae",117,true,"Туман над ставком","Mgła nad stawem","Pond mist"],
      ["#56522b","#242316","#8e8a4c","#d7da75",265,true,"Оливкове сонце","Oliwkowe słońce","Olive sun"],
      ["#dfeafa","#99aebb","#b7cfcb","#f9edcf",340,false,"Ранкова хмара","Poranna chmura","Morning cloud"],
      ["#42241f","#281a24","#92624f","#e1a674",151,true,"Бурштинові сутінки","Bursztynowy zmierzch","Amber twilight"],
    ],
  },
];

export const fluidTextures: Readonly<Record<HeroThemeMaterial, Localized>> = {
  glass: ["Скляні переливи", "Szklane refleksy", "Glass caustics"],
  lava: ["Розплавлені потоки", "Stopione potoki", "Molten streams"],
  mercury: ["Дзеркальні складки", "Lustrzane fałdy", "Mirror folds"],
  ink: ["Чорнильна імла", "Atramentowa mgła", "Ink diffusion"],
  gradient: ["Плавні переходи", "Płynne przejścia", "Color blends"],
};

export function fluidSurface(material: HeroThemeMaterial, [center, edge, accent, detail, angle]: FluidRow, index: number): string {
  // Shape shifts with the palette so the collection isn't ten hue swaps of one silhouette.
  const x = 68 + (index * 7) % 38;
  const y = 4 + (index * 13) % 37;
  const bend = 9 + (index * 11) % 27;
  const position = `${x}% ${y}%`;
  const opposite = `${45 - bend}% ${105 + bend}%`;
  const base = `linear-gradient(${angle}deg, ${edge} 2%, ${center} 48%, ${accent} 100%)`;
  const layers = (...gradients: string[]) => [...gradients, base].join(", ");
  switch (material) {
    case "glass":
      return layers(
        `radial-gradient(ellipse ${48 + bend}% 90% at ${position}, transparent 34%, ${detail}16 40%, ${detail}c9 44%, ${detail}34 49%, ${edge}82 55%, transparent 64%)`,
        `radial-gradient(ellipse 75% ${57 + bend}% at ${opposite}, transparent 44%, ${detail}15 52%, ${detail}9d 56%, ${accent}4d 62%, transparent 72%)`,
        `conic-gradient(from ${angle}deg at ${position}, ${detail}32, transparent, ${accent}6e, transparent 75%, ${detail}34)`,
      );
    case "lava":
      return layers(
        `radial-gradient(ellipse ${32 + bend}% 154% at ${position}, ${edge} 24%, ${center} 40%, ${accent}79 47%, ${detail}ed 52%, ${accent}db 57%, ${edge}98 69%, transparent 75%)`,
        `radial-gradient(ellipse 90% ${61 + bend}% at ${opposite}, transparent 36%, ${accent}84 45%, ${detail}cf 51%, ${accent}97 64%, ${edge}70 71%, transparent 76%)`,
        `linear-gradient(${angle + 39}deg, ${edge} 9%, transparent 38%, ${accent}ab 78%, ${center} 100%)`,
      );
    case "mercury": {
      const fold = index % 2 === 0 ? position : `${x - 37}% ${100 - y}%`;
      const trough = index % 3 === 0 ? `${bend + 9}% -25%` : opposite;
      return layers(
        `radial-gradient(ellipse ${47 + bend}% ${90 - bend}% at ${fold}, transparent 38%, ${detail}57 42%, ${detail} 46%, #ffffffeb 47.5%, ${detail}9c 49%, ${accent} 51.5%, ${edge}f1 57%, ${edge}29 68%, transparent 74%)`,
        `radial-gradient(ellipse ${71 + bend}% ${73 + bend}% at ${trough}, ${edge}f2 26%, ${center} 38%, ${accent}da 43%, ${detail}dc 48%, ${detail}67 50%, ${edge}c9 57%, transparent 72%)`,
        `conic-gradient(from ${angle}deg at ${fold}, ${detail}78, ${edge}f5, ${accent}cc, ${detail}8c, ${edge}db 84%, ${detail}78)`,
      );
    }
    case "ink":
      return layers(
        `radial-gradient(ellipse ${46 + bend}% 130% at ${position}, ${detail}ac 4%, ${accent}ca 31%, ${center}69 50%, transparent 73%)`,
        `radial-gradient(ellipse 77% ${58 + bend}% at ${opposite}, ${accent}b4 22%, ${accent}42 39%, ${detail}29 56%, transparent 74%)`,
        `conic-gradient(from ${angle}deg at 54% ${62 + y / 2}%, ${edge}86, transparent, ${detail}45, ${center}85, ${edge}86)`,
      );
    case "gradient":
      return layers(
        `radial-gradient(ellipse ${59 + bend}% 129% at ${position}, ${detail}d0 0%, ${accent}62 44%, transparent 76%)`,
        `radial-gradient(ellipse 88% ${70 + bend}% at ${opposite}, ${accent}d0 6%, ${accent}63 41%, transparent 77%)`,
      );
  }
}
