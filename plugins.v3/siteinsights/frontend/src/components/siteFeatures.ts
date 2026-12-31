export type SiteFeature = {
  text: string;
  aliases?: string[];
  domains?: string[];
};

// 站点特色说明参考《PT站点汇总 2026年8月》，按站点全称/别名/域名匹配快照站点。
export const siteFeatures: Record<string, SiteFeature> = {
  馒头: { text: '顶级综合站，含9KG资源', aliases: ['M-Team', 'MTeam'] },
  天空: {
    text: '高清综合站，热门影视，高清原盘纪录片特色',
    aliases: ['HDSky'],
    domains: ['hdsky.me'],
  },
  彩虹岛: {
    text: '高清综合站，DIY原盘，字幕特色',
    aliases: ['CHDBits'],
    domains: ['ptchdbits.co'],
  },
  听听歌: {
    text: '高清综合站，日韩影视，高清原盘，纪录片特色',
    aliases: ['TTG', 'ToTheGlory'],
    domains: ['totheglory.im'],
  },
  春天: {
    text: '高清综合站，x264重编码',
    aliases: ['不知道', '不可说', 'SpringSunday'],
    domains: ['springsunday.net'],
  },
  观众: {
    text: '高清综合站，主打DIY原盘、特效字幕、x264/x265重编码，web组',
    aliases: ['Audiences'],
    domains: ['audiences.me'],
  },
  憨憨: {
    text: '官组，高清综合站，动漫，纪录片，音乐，MV，短剧，Mod',
    aliases: ['HHanClub', '大聪明'],
    domains: ['hhanclub.net', 'hhanclub.top', 'hhanclub.world'],
  },
  猫站: {
    text: '高级综合站，顶级压制，MV，音乐，艺术写真，PT2P视频',
    aliases: ['PTer'],
    domains: ['pterclub.net'],
  },
  UBits: {
    text: '官组，DV原盘',
    aliases: ['你堡'],
    domains: ['ubits.club', 'ubits.cc'],
  },
  高清杜比: {
    text: '官组，高清站点，web组，AAC',
    aliases: ['杜比', 'HD Dolby', 'UHDDolby', '不可比'],
    domains: ['uhddolby.com'],
  },
  家园: {
    text: '高清综合站，DIY原盘，纪实专区',
    aliases: ['HDHome'],
    domains: ['hdhome.org'],
  },
  我堡: {
    text: '高清综合站，热门影视，DIY原盘，有声书，分享率要求',
    aliases: ['OurBits'],
    domains: ['ourbits.club', 'ourbits.io'],
  },
  熊猫高清: {
    text: '官组，压制，有声书，音乐',
    aliases: ['PANDA'],
    domains: ['pandapt.net'],
  },
  AGSVPT: {
    text: '高清影视综合站，官组',
    aliases: ['AGSV', '末日', '末日种子库'],
    domains: ['agsvpt.com', 'agsvpt.cn'],
  },
  织梦: {
    text: '官组，web',
    aliases: ['ZmPT', '皮卡丘', '不可梦'],
    domains: ['zmpt.cc'],
  },
  麒麟: {
    text: '官组，短剧',
    aliases: ['hdkyl', 'HDKylin'],
    domains: ['hdkyl.in', 'hdkylin.com'],
  },
  朋友: {
    text: 'x265重编码特色站点',
    aliases: ['FRDS', 'KeepFRDS', '月月'],
    domains: ['keepfrds.com'],
  },
  猪猪: {
    text: '动画片特色站，有HR',
    aliases: ['piggo', '二师兄', 'Piggo'],
    domains: ['piggo.me'],
  },
  青蛙: {
    text: '官组，VCB，儿童',
    aliases: ['qingwapit', '不可蛙', 'qingwa'],
    domains: ['qingwapt.com'],
  },
  高清视界: {
    text: '高清影视站点',
    aliases: ['HDArea', '好大'],
    domains: ['hdarea.club', 'hdarea.co'],
  },
  高清时间: {
    text: '高清影视站点',
    aliases: ['HDTime', '时光'],
    domains: ['hdtime.org'],
  },
  学校: {
    text: '学习教育资源特色站',
    aliases: ['BTSchool', '比特校园'],
    domains: ['btschool.club'],
  },
  蝶粉: {
    text: '华语影视特色站',
    aliases: ['DiscFan', '港知堂', '碟粉'],
    domains: ['discfan.net'],
  },
  聆音: {
    text: '电子书特色资源站',
    aliases: ['SoulVoice'],
    domains: ['pt.soulvoice.club'],
  },
  星空: {
    text: '全站web，新架构',
    aliases: ['star-space'],
    domains: ['star-space.net'],
  },
  吐鲁番: {
    text: '老牌字幕组，小体积',
    aliases: ['TLFBits', '吐鲁番eastg'],
    domains: ['pt.eastgame.org'],
  },
  莫妮卡: {
    text: '官组，短剧',
    aliases: ['monikadesign', 'MonikaDesign'],
    domains: ['monikadesign.uk'],
  },
  皇后: {
    text: '内站顶级音乐站点',
    aliases: ['OpenCD'],
    domains: ['open.cd'],
  },
  CARPT: {
    text: '官组，音乐，HR',
    aliases: ['CarPT', '车PT'],
    domains: ['carpt.net'],
  },
  幼儿园: {
    text: '动漫原盘特色站，动漫花园分享园',
    aliases: ['U2', 'dmhy', 'U2动漫花园'],
    domains: ['u2.dmhy.org'],
  },
  财神: {
    text: '喜剧，儿童剧',
    domains: ['cspt.top'],
  },
  朱雀: {
    text: '卡牌大师，页面独特',
    aliases: ['ZHUQUE', '火鸟'],
    domains: ['zhuque.in'],
  },
  星陨阁: {
    text: '国漫特色',
    domains: ['pt.xingyungept.org'],
  },
  'HD-Torrents': {
    text: '老牌高清站，专注优质影视',
    aliases: ['HDT'],
    domains: ['hd-torrents.org'],
  },
  红豆饭: {
    text: '综合转载站',
    aliases: ['HDFans'],
    domains: ['hdfans.org'],
  },
  铂金家: {
    text: '高清影视站，DIY原盘，特效字幕',
    aliases: ['PTHome'],
    domains: ['pthome.net'],
  },
  PT时间: {
    text: '高清综合站点，内含9KG资源及伞兵站长，5元神站',
    aliases: ['PTTime'],
    domains: ['pttime.org'],
  },
  烧包乐园: {
    text: 'AI老电影、剧集修复，高清站',
    aliases: ['烧包', 'PTSbao'],
    domains: ['ptsbao.club'],
  },
  Sunny: {
    text: '特效字幕',
    aliases: ['SunnyPT'],
    domains: ['sunnypt.top'],
  },
  萝莉: {
    text: '9KG',
    aliases: ['xiolin', 'xloli'],
    domains: ['mua.xloli.cc'],
  },
  IPT: {
    text: '大型综合站',
    domains: ['iptorrents.com'],
  },
  蝴蝶: {
    text: '华中科技大学',
    domains: ['zeus.hamsters.space'],
  },
  'Depth Studio': {
    text: '官组',
    aliases: ['DepthStudio'],
    domains: ['dstudio.me'],
  },
};

const featureByName = new Map<string, string>();
const featureByDomain = new Map<string, string>();
for (const [name, entry] of Object.entries(siteFeatures)) {
  featureByName.set(name.toLowerCase(), entry.text);
  for (const alias of entry.aliases ?? []) {
    if (alias) featureByName.set(alias.toLowerCase(), entry.text);
  }
  for (const domain of entry.domains ?? []) {
    if (domain) featureByDomain.set(domain.toLowerCase().replace(/^www\./, ''), entry.text);
  }
}

function hostOf(raw?: string) {
  if (!raw) return '';
  try {
    return new URL(raw).hostname.toLowerCase().replace(/^www\./, '');
  } catch {
    return '';
  }
}

export function featureFor(site: { name: string; url?: string }): string {
  const name = (site.name || '').trim().toLowerCase();
  if (name) {
    const direct = featureByName.get(name);
    if (direct) return direct;
  }
  const host = hostOf(site.url);
  if (!host) return '';
  for (const [domain, text] of featureByDomain) {
    if (host === domain || host.endsWith('.' + domain)) return text;
  }
  return '';
}
