"""ちょこまな しゃかい・れきし。起動は streamlit run app.py。

時代の名前と順番（時代の駅）→ くらしの写真 → 人物カード → 本の問題、の順に積み上げる。
写真は static/rekishi_images.bin、市販問題集の問題は暗号化した static/rekishi_book.bin に入れる。
本の問題を開く鍵は Streamlit の Secrets（HISTORY_CONTENT_KEY）にだけ置き、リポジトリには置かない。
"""
from base64 import b64decode, urlsafe_b64decode
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from uuid import UUID, uuid5
import zlib

import streamlit as st
from streamlit.components.v1 import declare_component

SOURCE = "history"
VERSION = "history-explore-2"
OLD_VERSION = "history-basics-1"   # 「時代たんけん」にまとめる前の版。送り残した記録だけ受け取る。
APP_VERSION = "1.0.0"
CATALOG_REVISION = VERSION + ":catalog-1"
HUB_URL = "https://chokomana-hkgx4uyxxezjtr2sj35jwj.streamlit.app/"
STATIC = Path(__file__).with_name("static")
PHOTO_BIN_NAME = "rekishi_images.bin"
BOOK_BIN_NAME = "rekishi_book.bin"
QUIZ_COUNT = 5

# ---------------------------------------------------------------------------
# 時代の駅。{漢字|よみ} はふりがな付きで表示し、読み上げにはよみを使う。
# years は「ながさくらべ」の帯の長さ（およその年数）。
# ---------------------------------------------------------------------------
ERAS = [
    dict(id="jomon", name="{縄文|じょうもん}", reading="じょうもん", color="#9a6b3f", years=13600,
         start="{約|やく}1{万|まん}6000{年前|ねんまえ}から",
         line="{狩|か}りや {魚|さかな}とり、{木|き}の{実|み}あつめで くらした。{縄|なわ}の もようの {土器|どき}を つくった。"),
    dict(id="yayoi", name="{弥生|やよい}", reading="やよい", color="#c08a2d", years=650,
         start="{約|やく}2400{年前|ねんまえ}から",
         line="お{米|こめ}づくりが {始|はじ}まった。むらが できて、やがて くにが {生|う}まれた。"),
    dict(id="kofun", name="{古墳|こふん}", reading="こふん", color="#7c8c3a", years=350,
         start="{約|やく}1750{年前|ねんまえ}から",
         line="{王|おう}や {豪族|ごうぞく}の {大|おお}きな お{墓|はか}「{古墳|こふん}」が つくられた。"),
    dict(id="asuka", name="{飛鳥|あすか}", reading="あすか", color="#3f8a6a", years=120,
         start="592{年|ねん}から",
         line="{聖徳太子|しょうとくたいし}が {活躍|かつやく}した。{仏教|ぶっきょう}が {広|ひろ}まり、{法隆寺|ほうりゅうじ}が {建|た}てられた。"),
    dict(id="nara", name="{奈良|なら}", reading="なら", color="#2f7f8f", years=84,
         start="710{年|ねん}から",
         line="{都|みやこ}は {奈良|なら}の {平城京|へいじょうきょう}。{大|おお}きな {大仏|だいぶつ}が つくられた。"),
    dict(id="heian", name="{平安|へいあん}", reading="へいあん", color="#5a6fb0", years=391,
         start="794{年|ねん}から",
         line="{都|みやこ}は {京都|きょうと}の {平安京|へいあんきょう}。{貴族|きぞく}が はなやかに くらし、かな{文字|もじ}が {生|う}まれた。"),
    dict(id="kamakura", name="{鎌倉|かまくら}", reading="かまくら", color="#8a5aa8", years=148,
         start="1185{年|ねん}ごろから",
         line="{武士|ぶし}の {政治|せいじ}が {始|はじ}まった。{源頼朝|みなもとのよりとも}が {鎌倉|かまくら}に {幕府|ばくふ}を {開|ひら}いた。"),
    dict(id="muromachi", name="{室町|むろまち}", reading="むろまち", color="#b0507a", years=237,
         start="1336{年|ねん}ごろから",
         line="{足利|あしかが}の {幕府|ばくふ}が {京都|きょうと}に できた。{金閣|きんかく}や {銀閣|ぎんかく}が {建|た}てられた。おわりの ころは {戦国時代|せんごくじだい}。"),
    dict(id="azuchi", name="{安土桃山|あづちももやま}", reading="あづちももやま", color="#c0483a", years=30,
         start="1573{年|ねん}から",
         line="{織田信長|おだのぶなが}と {豊臣秀吉|とよとみひでよし}が {天下統一|てんかとういつ}を めざした。{大|おお}きな お{城|しろ}が {建|た}てられた。"),
    dict(id="edo", name="{江戸|えど}", reading="えど", color="#d0702a", years=265,
         start="1603{年|ねん}から",
         line="{徳川家康|とくがわいえやす}が {江戸|えど}に {幕府|ばくふ}を {開|ひら}いた。260{年|ねん}あまり、{大|おお}きな {戦|いくさ}の ない {世|よ}の{中|なか}が つづいた。"),
    dict(id="meiji", name="{明治|めいじ}", reading="めいじ", color="#3a6ea8", years=44,
         start="1868{年|ねん}から",
         line="{西洋|せいよう}の {文化|ぶんか}を とり{入|い}れた。{日本|にほん}で はじめて {汽車|きしゃ}が {走|はし}った。"),
    dict(id="taisho", name="{大正|たいしょう}", reading="たいしょう", color="#2f8a8a", years=14,
         start="1912{年|ねん}から",
         line="{東京駅|とうきょうえき}が できた。{電車|でんしゃ}や {洋服|ようふく}が {町|まち}に {広|ひろ}がった。"),
    dict(id="showa", name="{昭和|しょうわ}", reading="しょうわ", color="#4f7a3a", years=63,
         start="1926{年|ねん}から",
         line="{大|おお}きな {戦争|せんそう}が あった。そのあと {新幹線|しんかんせん}が {走|はし}り、テレビが {広|ひろ}まった。"),
    dict(id="heisei", name="{平成|へいせい}", reading="へいせい", color="#6a5aa0", years=30,
         start="1989{年|ねん}から",
         line="インターネットや {携帯電話|けいたいでんわ}が {広|ひろ}まった。"),
    dict(id="reiwa", name="{令和|れいわ}", reading="れいわ", color="#a8507a", years=7,
         start="2019{年|ねん}から",
         line="いまの {時代|じだい}。きみが {生|い}きている {時代|じだい}。"),
]
ERA_IDS = [era["id"] for era in ERAS]
ERA_INDEX = {ident: index for index, ident in enumerate(ERA_IDS)}

PEOPLE = [
    dict(id="himiko", era="yayoi", name="{卑弥呼|ひみこ}", reading="ひみこ",
         line="{邪馬台国|やまたいこく}の {女王|じょおう}。{中国|ちゅうごく}に {使|つか}いを {送|おく}った。"),
    dict(id="shotoku", era="asuka", name="{聖徳太子|しょうとくたいし}", reading="しょうとくたいし",
         line="{十七条|じゅうしちじょう}の {憲法|けんぽう}を つくり、{法隆寺|ほうりゅうじ}を {建|た}てた。"),
    dict(id="shomu", era="nara", name="{聖武天皇|しょうむてんのう}", reading="しょうむてんのう",
         line="{奈良|なら}に {大|おお}きな {大仏|だいぶつ}を つくった {天皇|てんのう}。"),
    dict(id="murasaki", era="heian", name="{紫式部|むらさきしきぶ}", reading="むらさきしきぶ",
         line="「{源氏物語|げんじものがたり}」という {長|なが}い お{話|はなし}を {書|か}いた。"),
    dict(id="yoritomo", era="kamakura", name="{源頼朝|みなもとのよりとも}", reading="みなもとのよりとも",
         line="{鎌倉|かまくら}に {幕府|ばくふ}を {開|ひら}いた {武士|ぶし}。"),
    dict(id="yoshimitsu", era="muromachi", name="{足利義満|あしかがよしみつ}", reading="あしかがよしみつ",
         line="{金色|きんいろ}の {金閣|きんかく}を {建|た}てた {将軍|しょうぐん}。"),
    dict(id="nobunaga", era="azuchi", name="{織田信長|おだのぶなが}", reading="おだのぶなが",
         line="{鉄砲|てっぽう}を つかって {戦|たたか}い、{天下統一|てんかとういつ}を めざした。"),
    dict(id="hideyoshi", era="azuchi", name="{豊臣秀吉|とよとみひでよし}", reading="とよとみひでよし",
         line="{天下統一|てんかとういつ}を はたし、{大阪城|おおさかじょう}を {建|た}てた。"),
    dict(id="ieyasu", era="edo", name="{徳川家康|とくがわいえやす}", reading="とくがわいえやす",
         line="{江戸|えど}に {幕府|ばくふ}を {開|ひら}いた。"),
    dict(id="hokusai", era="edo", name="{葛飾北斎|かつしかほくさい}", reading="かつしかほくさい",
         line="{大|おお}きな {波|なみ}と {富士山|ふじさん}の {絵|え}を かいた。"),
    dict(id="inou", era="edo", name="{伊能忠敬|いのうただたか}", reading="いのうただたか",
         line="{日本中|にほんじゅう}を {歩|ある}いて、{正確|せいかく}な {地図|ちず}を つくった。"),
    dict(id="ryoma", era="edo", name="{坂本龍馬|さかもとりょうま}", reading="さかもとりょうま",
         line="{薩摩|さつま}と {長州|ちょうしゅう}を {仲直|なかなお}りさせ、{新|あたら}しい {時代|じだい}を めざした。"),
    dict(id="noguchi", era="meiji", name="{野口英世|のぐちひでよ}", reading="のぐちひでよ",
         line="{病気|びょうき}の もとを {研究|けんきゅう}した お{医者|いしゃ}さん。"),
]
PERSON_IDS = [person["id"] for person in PEOPLE]


# ---- ことばカード（初級） ------------------------------------------------------------------
# 時代ごとの大事なことば。説明は、本の文章を使わず、このアプリのために書いたもの。
# 時代|id|ことば|読み|説明（説明には、ことばそのものを入れない。クイズで説明からことばを選ぶため）
WORD_ROWS = """
jomon|kaizuka|{貝塚|かいづか}|かいづか|{大昔|おおむかし}の {人|ひと}が、{食|た}べた {貝|かい}がらなどを すてた ところ。
jomon|jomondoki|{縄文土器|じょうもんどき}|じょうもんどき|{縄|なわ}を ころがして もようを つけた、{土|つち}を {焼|や}いた うつわ。
jomon|tateana|たて{穴住居|あなじゅうきょ}|たてあなじゅうきょ|{地面|じめん}を ほって {柱|はしら}を {立|た}て、{草|くさ}の {屋根|やね}を かけた {家|いえ}。
jomon|dogu|{土偶|どぐう}|どぐう|{土|つち}で つくった {人|ひと}の {形|かたち}の {人形|にんぎょう}。おいのりに {使|つか}ったと {考|かんが}えられている。
jomon|sannai|{三内丸山遺跡|さんないまるやまいせき}|さんないまるやまいせき|{青森県|あおもりけん}で {見|み}つかった、とても {大|おお}きな むらの あと。
yayoi|inasaku|{稲作|いなさく}|いなさく|{田|た}んぼで お{米|こめ}を {育|そだ}てること。{大陸|たいりく}から {伝|つた}わった。
yayoi|takayuka|{高床倉庫|たかゆかそうこ}|たかゆかそうこ|とれた お{米|こめ}を しまう、ゆかの {高|たか}い {建物|たてもの}。ねずみや しめりけを ふせぐ。
yayoi|yayoidoki|{弥生土器|やよいどき}|やよいどき|うすくて かたい、かざりの {少|すく}ない {土|つち}の うつわ。
yayoi|dotaku|{銅鐸|どうたく}|どうたく|{青銅|せいどう}で つくった つりがねの {形|かたち}の {道具|どうぐ}。まつりに {使|つか}った。
yayoi|yamatai|{邪馬台国|やまたいこく}|やまたいこく|{女王|じょおう}が おさめていた、30ほどの くにを まとめた {国|くに}。
kofun|kofun|{古墳|こふん}|こふん|{王|おう}や {力|ちから}の ある {人|ひと}の ために、{土|つち}を もり{上|あ}げて つくった {大|おお}きな おはか。
kofun|zenpo|{前方後円墳|ぜんぽうこうえんふん}|ぜんぽうこうえんふん|{四角|しかく}と {丸|まる}を つなげた、かぎあなの ような {形|かたち}の おはか。
kofun|haniwa|{埴輪|はにわ}|はにわ|おはかの まわりに ならべた、{人|ひと}や {馬|うま}や {家|いえ}の {形|かたち}の {焼|や}き{物|もの}。
kofun|toraijin|{渡来人|とらいじん}|とらいじん|{中国|ちゅうごく}や {朝鮮半島|ちょうせんはんとう}から {来|き}て、{漢字|かんじ}や {技術|ぎじゅつ}を {伝|つた}えた {人|ひと}びと。
kofun|yamato|{大和政権|やまとせいけん}|やまとせいけん|{今|いま}の {奈良県|ならけん}を {中心|ちゅうしん}に、{王|おう}と {豪族|ごうぞく}が つくった まとまり。
asuka|kenpo17|{十七条|じゅうしちじょう}の{憲法|けんぽう}|じゅうしちじょうのけんぽう|{役人|やくにん}の {心|こころ}がまえを しめした きまり。「{和|わ}を {大切|たいせつ}に」で {始|はじ}まる。
asuka|kenzuishi|{遣隋使|けんずいし}|けんずいし|{進|すす}んだ しくみや {文化|ぶんか}を {学|まな}ぶため、{中国|ちゅうごく}の「{隋|ずい}」に {送|おく}った {使|つか}い。
asuka|horyuji|{法隆寺|ほうりゅうじ}|ほうりゅうじ|{今|いま}も のこる、{世界|せかい}で いちばん {古|ふる}い {木|き}の {建物|たてもの}の お{寺|てら}。
asuka|taika|{大化|たいか}の{改新|かいしん}|たいかのかいしん|{天皇|てんのう}を {中心|ちゅうしん}に した {国|くに}づくりを {始|はじ}めた、{政治|せいじ}の {大|おお}きな {改革|かいかく}。
asuka|taiho|{大宝律令|たいほうりつりょう}|たいほうりつりょう|{国|くに}を おさめる ための きまりを まとめた、はじめての {本格的|ほんかくてき}な {法律|ほうりつ}。
nara|heijokyo|{平城京|へいじょうきょう}|へいじょうきょう|{中国|ちゅうごく}の {都|みやこ}を {手本|てほん}に して、{奈良|なら}に つくった {都|みやこ}。
nara|daibutsu|{東大寺|とうだいじ}の{大仏|だいぶつ}|とうだいじのだいぶつ|{仏教|ぶっきょう}の {力|ちから}で {国|くに}を {守|まも}ろうと つくった、とても {大|おお}きな {仏像|ぶつぞう}。
nara|shosoin|{正倉院|しょうそういん}|しょうそういん|{天皇|てんのう}の {宝物|たからもの}を しまった {倉|くら}。{遠|とお}い {国|くに}から {来|き}た {品|しな}も ある。
nara|kentoshi|{遣唐使|けんとうし}|けんとうし|{中国|ちゅうごく}の「{唐|とう}」に {送|おく}った {使|つか}い。{船|ふね}で {海|うみ}を わたった。
nara|manyoshu|{万葉集|まんようしゅう}|まんようしゅう|{天皇|てんのう}から {農民|のうみん}まで、いろいろな {人|ひと}の {歌|うた}を {集|あつ}めた {本|ほん}。
heian|heiankyo|{平安京|へいあんきょう}|へいあんきょう|{京都|きょうと}に つくられ、その{後|ご} 1000{年|ねん}{以上|いじょう} {都|みやこ}だった ところ。
heian|kizoku|{貴族|きぞく}|きぞく|{朝廷|ちょうてい}で {高|たか}い {位|くらい}に つき、はなやかな くらしを した {人|ひと}びと。
heian|kana|かな{文字|もじ}|かなもじ|{漢字|かんじ}を もとに {日本|にほん}で つくられた、ひらがなと カタカナ。
heian|genji|{源氏物語|げんじものがたり}|げんじものがたり|{紫式部|むらさきしきぶ}が {書|か}いた、{長|なが}い {物語|ものがたり}。
heian|byodoin|{平等院鳳凰堂|びょうどういんほうおうどう}|びょうどういんほうおうどう|10{円玉|えんだま}に えがかれている、{京都府|きょうとふ}{宇治市|うじし}の {建物|たてもの}。
heian|bushi|{武士|ぶし}|ぶし|{土地|とち}を {守|まも}るために {武器|ぶき}を {持|も}ち、{戦|たたか}うことを {仕事|しごと}に した {人|ひと}びと。
kamakura|bakufu|{鎌倉幕府|かまくらばくふ}|かまくらばくふ|{源頼朝|みなもとのよりとも}が {開|ひら}いた、{武士|ぶし}が {政治|せいじ}を する しくみ。
kamakura|goon|ご{恩|おん}と{奉公|ほうこう}|ごおんとほうこう|{将軍|しょうぐん}が {土地|とち}を {守|まも}り、{武士|ぶし}は {将軍|しょうぐん}の ために {戦|たたか}う という むすびつき。
kamakura|shikken|{執権|しっけん}|しっけん|{将軍|しょうぐん}を {助|たす}ける {役|やく}。{北条氏|ほうじょうし}が この{役|やく}に ついて {政治|せいじ}を {動|うご}かした。
kamakura|genko|{元寇|げんこう}|げんこう|モンゴルの {国|くに}「{元|げん}」が、2{回|かい} {日本|にほん}に せめてきた できごと。
kamakura|shikimoku|{御成敗式目|ごせいばいしきもく}|ごせいばいしきもく|{武士|ぶし}の ために つくられた、はじめての きまり。さいばんの よりどころに なった。
muromachi|bakufu2|{室町幕府|むろまちばくふ}|むろまちばくふ|{足利尊氏|あしかがたかうじ}が {京都|きょうと}に {開|ひら}いた、{武士|ぶし}の {政治|せいじ}の しくみ。
muromachi|kinkaku|{金閣|きんかく}|きんかく|{足利義満|あしかがよしみつ}が {京都|きょうと}に {建|た}てた、{金|きん}ぱくを はった {建物|たてもの}。
muromachi|ginkaku|{銀閣|ぎんかく}|ぎんかく|{足利義政|あしかがよしまさ}が {京都|きょうと}に {建|た}てた、おちついた ふんいきの {建物|たてもの}。
muromachi|onin|{応仁|おうにん}の{乱|らん}|おうにんのらん|{京都|きょうと}で 11{年|ねん}も つづいた {大|おお}きな {戦|たたか}い。このあと {戦国|せんごく}の {世|よ}に なった。
muromachi|suibokuga|{水墨画|すいぼくが}|すいぼくが|すみの こい・うすいで えがく {絵|え}。{雪舟|せっしゅう}が {有名|ゆうめい}。
muromachi|gekokujo|{下剋上|げこくじょう}|げこくじょう|{身分|みぶん}の {下|した}の {者|もの}が、{実力|じつりょく}で {上|うえ}の {者|もの}を たおすこと。
azuchi|teppo|{鉄砲|てっぽう}|てっぽう|ポルトガル{人|じん}が {種子島|たねがしま}に {伝|つた}えた {武器|ぶき}。{戦|たたか}い{方|かた}を {大|おお}きく {変|か}えた。
azuchi|kirisuto|キリスト{教|きょう}|きりすときょう|ザビエルが {日本|にほん}に {伝|つた}えた、ヨーロッパの {教|おし}え。
azuchi|rakuichi|{楽市|らくいち}・{楽座|らくざ}|らくいちらくざ|だれでも {自由|じゆう}に {商売|しょうばい}が できるように した きまり。{織田信長|おだのぶなが}が {行|おこな}った。
azuchi|kenchi|{太閤検地|たいこうけんち}|たいこうけんち|{全国|ぜんこく}の {田畑|たはた}の {広|ひろ}さと、とれる お{米|こめ}の {量|りょう}を しらべたこと。
azuchi|katanagari|{刀狩|かたながり}|かたながり|{農民|のうみん}から {刀|かたな}や やりを とりあげたこと。{豊臣秀吉|とよとみひでよし}が {行|おこな}った。
azuchi|sekigahara|{関ヶ原|せきがはら}の{戦|たたか}い|せきがはらのたたかい|1600{年|ねん}、{徳川家康|とくがわいえやす}が {勝|か}って {天下|てんか}を とる きっかけに なった {戦|たたか}い。
edo|edobakufu|{江戸幕府|えどばくふ}|えどばくふ|{徳川家康|とくがわいえやす}が {開|ひら}き、およそ 260{年|ねん} つづいた {武士|ぶし}の {政治|せいじ}の しくみ。
edo|sankin|{参勤交代|さんきんこうたい}|さんきんこうたい|{大名|だいみょう}が 1{年|ねん}おきに、{自分|じぶん}の {国|くに}と {江戸|えど}を {行|い}き{来|き}する きまり。
edo|sakoku|{鎖国|さこく}|さこく|{外国|がいこく}との {行|い}き{来|き}や {貿易|ぼうえき}を、きびしく {制限|せいげん}したこと。
edo|terakoya|{寺子屋|てらこや}|てらこや|{町|まち}や {村|むら}の {子|こ}どもが、{読|よ}み・{書|か}き・そろばんを {習|なら}った ところ。
edo|ukiyoe|{浮世絵|うきよえ}|うきよえ|{町|まち}の {人|ひと}びとに {人気|にんき}だった {絵|え}。{版画|はんが}で たくさん {刷|す}られた。
edo|kurofune|{黒船|くろふね}|くろふね|1853{年|ねん}に アメリカの ペリーが {乗|の}ってきた、{黒|くろ}い {大|おお}きな {船|ふね}。
meiji|ishin|{明治維新|めいじいしん}|めいじいしん|{江戸幕府|えどばくふ}が {終|お}わり、{新|あたら}しい {国|くに}の しくみを つくった {大|おお}きな {改革|かいかく}。
meiji|kaika|{文明開化|ぶんめいかいか}|ぶんめいかいか|{鉄道|てつどう}・ガス{灯|とう}・{洋服|ようふく}など、{西洋|せいよう}の ものが どんどん {入|はい}ってきたこと。
meiji|haihan|{廃藩置県|はいはんちけん}|はいはんちけん|{藩|はん}を やめて {県|けん}を {置|お}き、{国|くに}が {全国|ぜんこく}を まとめて おさめるように したこと。
meiji|tomioka|{富岡製糸場|とみおかせいしじょう}|とみおかせいしじょう|{群馬県|ぐんまけん}に {国|くに}が つくった、{生糸|きいと}を つくる {大|おお}きな {工場|こうじょう}。
meiji|teikokukenpo|{大日本帝国憲法|だいにっぽんていこくけんぽう}|だいにっぽんていこくけんぽう|1889{年|ねん}に できた、アジアで はじめての {本格的|ほんかくてき}な {憲法|けんぽう}。
meiji|nichiro|{日露戦争|にちろせんそう}|にちろせんそう|1904{年|ねん}に {始|はじ}まった、{日本|にほん}と ロシアの {戦争|せんそう}。
taisho|democracy|{大正|たいしょう}デモクラシー|たいしょうでもくらしー|「{政治|せいじ}に みんなの {声|こえ}を」と もとめる {動|うご}きが {広|ひろ}がったこと。
taisho|ww1|{第一次世界大戦|だいいちじせかいたいせん}|だいいちじせかいたいせん|1914{年|ねん}に ヨーロッパで {始|はじ}まった、{世界|せかい}を まきこむ {大|おお}きな {戦争|せんそう}。
taisho|komesodo|{米騒動|こめそうどう}|こめそうどう|お{米|こめ}の ねだんが {上|あ}がりすぎて、{全国|ぜんこく}で さわぎが おきた できごと。
taisho|shinsai|{関東大震災|かんとうだいしんさい}|かんとうだいしんさい|1923{年|ねん}、{東京|とうきょう}や {横浜|よこはま}が {大|おお}きな ひがいを うけた {地震|じしん}。
taisho|senkyo|{普通選挙法|ふつうせんきょほう}|ふつうせんきょほう|25さい{以上|いじょう}の {男|おとこ}の {人|ひと}なら、だれでも {投票|とうひょう}できるように した {法律|ほうりつ}。
showa|taiheiyo|{太平洋戦争|たいへいようせんそう}|たいへいようせんそう|1941{年|ねん}に {始|はじ}まり、1945{年|ねん}に {終|お}わった、{日本|にほん}と アメリカなどとの {戦争|せんそう}。
showa|genbaku|{原子爆弾|げんしばくだん}|げんしばくだん|1945{年|ねん}8{月|がつ}、{広島|ひろしま}と {長崎|ながさき}に {落|お}とされた ばくだん。
showa|kenpo|{日本国憲法|にほんこくけんぽう}|にほんこくけんぽう|{戦争|せんそう}の あとに できた、{今|いま}の {日本|にほん}の いちばん {大切|たいせつ}な きまり。
showa|seicho|{高度経済成長|こうどけいざいせいちょう}|こうどけいざいせいちょう|{工業|こうぎょう}が のびて、くらしが どんどん ゆたかに なった {時期|じき}。
showa|shinkansen|{東海道新幹線|とうかいどうしんかんせん}|とうかいどうしんかんせん|1964{年|ねん}に {東京|とうきょう}と {大阪|おおさか}の {間|あいだ}で {走|はし}りはじめた、ゆめの {超特急|ちょうとっきゅう}。
showa|olympic|{東京|とうきょう}オリンピック（1964{年|ねん}）|とうきょうおりんぴっく|1964{年|ねん}に、アジアで はじめて {開|ひら}かれた スポーツの {大会|たいかい}。
heisei|shohizei|{消費税|しょうひぜい}|しょうひぜい|{買|か}い{物|もの}を するときに はらう {税金|ぜいきん}。1989{年|ねん}に {始|はじ}まった。
heisei|hanshin|{阪神|はんしん}・{淡路大震災|あわじだいしんさい}|はんしんあわじだいしんさい|1995{年|ねん}、{兵庫県|ひょうごけん}を {中心|ちゅうしん}に {大|おお}きな ひがいが {出|で}た {地震|じしん}。
heisei|higashi|{東日本大震災|ひがしにほんだいしんさい}|ひがしにほんだいしんさい|2011{年|ねん}、{東北地方|とうほくちほう}を {中心|ちゅうしん}に {大|おお}きな {津波|つなみ}が おそった {地震|じしん}。
heisei|internet|インターネット|いんたーねっと|{世界中|せかいじゅう}の コンピューターを つなぐ しくみ。{平成|へいせい}の {間|あいだ}に {広|ひろ}まった。
heisei|ondanka|{地球温暖化|ちきゅうおんだんか}|ちきゅうおんだんか|{地球|ちきゅう}の {気温|きおん}が {上|あ}がっていく {問題|もんだい}。{世界|せかい}で {対策|たいさく}を {話|はな}し{合|あ}っている。
reiwa|hajimari|{令和|れいわ}の はじまり|れいわのはじまり|2019{年|ねん}5{月|がつ}に {新|あたら}しい {天皇|てんのう}が {位|くらい}に つき、{元号|げんごう}が {変|か}わったこと。
reiwa|corona|{新型|しんがた}コロナウイルス|しんがたころなういるす|2020{年|ねん}ごろから {世界中|せかいじゅう}に {広|ひろ}がった {病気|びょうき}の もと。マスクや {手洗|てあら}いが {広|ひろ}まった。
reiwa|tokyo2020|{東京|とうきょう}2020オリンピック|とうきょうにーぜろにーぜろおりんぴっく|{病気|びょうき}の {流行|りゅうこう}で 1{年|ねん} のびて、2021{年|ねん}に {開|ひら}かれた スポーツの {大会|たいかい}。
reiwa|ai|{生成|せいせい}AI|せいせいえーあい|{文章|ぶんしょう}や {絵|え}を つくる コンピューターの しくみ。{急|きゅう}に {広|ひろ}まった。
"""
WORDS = []
for _row in WORD_ROWS.strip().splitlines():
    _era, _key, _name, _reading, _line = re.split(r"\|(?![^{}]*\})", _row)   # ふりがなの中の | では区切らない
    WORDS.append(dict(id=_key, era=_era, name=_name, reading=_reading, line=_line))
WORD_IDS = [word["id"] for word in WORDS]
assert len(set(WORD_IDS)) == len(WORD_IDS) and all(word["era"] in ERA_INDEX for word in WORDS)

# 写真（Wikimedia Commons）。説明文はこのアプリのために書いたもの。
PHOTO_ROWS = """
jomon_doki|jomon|{縄文土器|じょうもんどき}。{火|ひ}が もえているような {形|かたち}。
jomon_dogu|jomon|{土偶|どぐう}。{土|つち}で つくった {人形|にんぎょう}。
jomon_house|jomon|{竪穴住居|たてあなじゅうきょ}の {中|なか}。{地面|じめん}を ほって つくった {家|いえ}で くらした（{復元|ふくげん}）。
yayoi_souko|yayoi|{高床倉庫|たかゆかそうこ}。お{米|こめ}を ねずみや しめりけから まもった（{復元|ふくげん}）。
yayoi_dotaku|yayoi|{銅鐸|どうたく}。おまつりに {使|つか}った、かねの {形|かたち}の {道具|どうぐ}。
yayoi_mura|yayoi|{登呂遺跡|とろいせき}（{静岡県|しずおかけん}）。お{米|こめ}づくりを した むらの あと（{復元|ふくげん}）。
kofun_daisen|kofun|{大仙古墳|だいせんこふん}。{日本|にほん}で いちばん {大|おお}きな お{墓|はか}。
kofun_haniwa|kofun|{埴輪|はにわ}。よろいを {着|き}た {武人|ぶじん}の {形|かたち}。
kofun_uma|kofun|{馬|うま}の {形|かたち}の {埴輪|はにわ}。
asuka_horyuji|asuka|{法隆寺|ほうりゅうじ}の {五重塔|ごじゅうのとう}。いまも のこる {世界|せかい}で いちばん {古|ふる}い {木|き}の {建物|たてもの}の なかま。
nara_daibutsu|nara|{東大寺|とうだいじ}の {大仏|だいぶつ}。
nara_daibutsuden|nara|{大仏|だいぶつ}が いる {東大寺|とうだいじ}の {大仏殿|だいぶつでん}。
nara_shosoin|nara|{正倉院|しょうそういん}。{大切|たいせつ}な {宝物|ほうもつ}を しまった {倉|くら}。
heian_byodoin|heian|{平等院鳳凰堂|びょうどういんほうおうどう}。10{円玉|えんだま}に かかれている {建物|たてもの}。
heian_itsukushima|heian|{厳島神社|いつくしまじんじゃ}の {鳥居|とりい}。{海|うみ}の {中|なか}に {立|た}っている。
kamakura_daibutsu|kamakura|{鎌倉|かまくら}の {大仏|だいぶつ}。
kamakura_genko|kamakura|{攻|せ}めてきた {元|げん}の {軍|ぐん}と {戦|たたか}う {武士|ぶし}の {絵|え}。
kamakura_kongo|kamakura|{金剛力士像|こんごうりきしぞう}。{東大寺|とうだいじ}の {門|もん}を まもる。
muromachi_kinkaku|muromachi|{金閣|きんかく}。{金色|きんいろ}に かがやく お{寺|てら}の {建物|たてもの}。
muromachi_noh|muromachi|{能|のう}の {舞台|ぶたい}。{能|のう}は この{時代|じだい}に できあがった。
azuchi_matsumoto|azuchi|{松本城|まつもとじょう}。この{時代|じだい}に {建|た}てられた {天守|てんしゅ}が いまも のこる。
azuchi_nanban|azuchi|{南蛮屏風|なんばんびょうぶ}。ポルトガルの {船|ふね}が やってきた。
edo_nami|edo|{葛飾北斎|かつしかほくさい}の {絵|え}。{大|おお}きな {波|なみ}の むこうに {富士山|ふじさん}。
edo_nihonbashi|edo|{歌川広重|うたがわひろしげ}の {絵|え}。{東海道|とうかいどう}の はじまりの {日本橋|にほんばし}。
edo_dejima|edo|{長崎|ながさき}の {出島|でじま}（{模型|もけい}）。オランダと {貿易|ぼうえき}を した。
meiji_kikansha|meiji|1{号機関車|ごうきかんしゃ}。{日本|にほん}で はじめての {鉄道|てつどう}を {走|はし}った。
meiji_tomioka|meiji|{富岡製糸場|とみおかせいしじょう}。{生糸|きいと}を つくった {工場|こうじょう}。
meiji_rokumeikan|meiji|{鹿鳴館|ろくめいかん}。{西洋|せいよう}ふうの パーティーを ひらいた {建物|たてもの}。
taisho_tokyoeki|taisho|{東京駅|とうきょうえき}。{大正|たいしょう}3{年|ねん}に できた れんがの {駅|えき}。
showa_shinkansen|showa|0{系|けい}{新幹線|しんかんせん}。{昭和|しょうわ}39{年|ねん}に {走|はし}りはじめた。
showa_tower|showa|{東京|とうきょう}タワー。{昭和|しょうわ}33{年|ねん}に できた。
heisei_skytree|heisei|{東京|とうきょう}スカイツリー。{平成|へいせい}24{年|ねん}に できた。
reiwa_n700s|reiwa|N700S{新幹線|しんかんせん}。{令和|れいわ}2{年|ねん}に {走|はし}りはじめた。
"""


def strip_ruby(text):
    return re.sub(r"\{([^|{}]+)\|[^{}]+\}", r"\1", text)


def speech_text(text):
    return re.sub(r"\{[^|{}]+\|([^{}]+)\}", r"\1", text)


def setting(name, default=""):
    try:
        return str(st.secrets.get(name, os.environ.get(name, default)) or "").strip()
    except (FileNotFoundError, KeyError):
        return os.environ.get(name, default)


def https(url):
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username


def iso(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse(value):
    if not isinstance(value, str) or len(value) > 32:
        raise ValueError("invalid timestamp")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("missing timezone")
    return result.astimezone(timezone.utc)


def medal_grade(correct, total):
    if total <= 10:
        return ("gold", "silver", "bronze")[total - correct] if total - correct <= 2 else "white"
    return next((name for name, pct in (("gold", 90), ("silver", 80), ("bronze", 70))
                 if correct * 100 >= total * pct), "white")


# ---- 写真のbin（b"CMHB1" + 4バイトの目次の長さ + 目次JSON + 画像） -------------------------
def load_photo_index(path=STATIC / PHOTO_BIN_NAME):
    try:
        with open(path, "rb") as handle:
            if handle.read(5) != b"CMHB1":
                return {}, 0
            size = int.from_bytes(handle.read(4), "big")
            index = json.loads(handle.read(size))
            return index, 9 + size
    except (OSError, ValueError):
        return {}, 0


PHOTO_INDEX, PHOTO_DATA_START = load_photo_index()


def bin_entry(key):
    entry = PHOTO_INDEX.get("files", {}).get(key)
    if not entry:
        return None
    return {**{k: entry[k] for k in ("type", "credit", "license", "page") if k in entry},
            "bin": [PHOTO_DATA_START + entry["offset"], entry["length"]]}


PHOTOS = {}
for _row in PHOTO_ROWS.strip().splitlines():
    _key, _era, _caption = _row.split("|", 2)
    _entry = bin_entry(_key)
    if _entry:
        PHOTOS[_key] = dict(key=_key, era=_era, caption=_caption, **_entry)
EDO_PICTURES = {key[4:]: bin_entry(key) for key in PHOTO_INDEX.get("files", {}) if key.startswith("edo:")}
PHOTO_IDS = sorted(PHOTOS)


# ---- 本の問題（暗号化） ----------------------------------------------------------------
def content_key():
    raw = setting("HISTORY_CONTENT_KEY")
    if not raw:
        return None
    try:
        key = urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except ValueError:
        return None
    return key if len(key) == 32 else None


@st.cache_resource(show_spinner=False)
def load_book(key_digest):
    """鍵があれば問題集の問題を復号する。鍵そのものはキャッシュのキーに使わない。"""
    key = content_key()
    if not key or hashlib.sha256(key).hexdigest() != key_digest:
        return None
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    blob = (STATIC / BOOK_BIN_NAME).read_bytes()
    if blob[:5] != b"CMHK1":
        raise ValueError("unknown book file")
    data = AESGCM(key).decrypt(blob[5:17], blob[17:], b"chokomana-history-book")
    return json.loads(zlib.decompress(data))


def book_or_none():
    key = content_key()
    if not key or not (STATIC / BOOK_BIN_NAME).exists():
        return None, "nokey" if not key else "nofile"
    try:
        return load_book(hashlib.sha256(key).hexdigest()), "ok"
    except Exception as error:  # 鍵の誤りなどは「開けない」として扱う
        logging.getLogger(__name__).warning("history book unavailable: %s", type(error).__name__)
        return None, "badkey"


def book_parts(book):
    """本の問題の各空らん・小問を、問題IDで引けるようにする。"""
    parts = {}
    for item in book or []:
        for index, part in enumerate(item["parts"]):
            label = part["label"] or "1"
            short = re.sub(r"[^0-9A-Za-z]", "", label.translate(str.maketrans("①②③④⑤⑥⑦⑧⑨", "123456789")))
            ident = "history.book." + item["id"] + "." + (short or str(index + 1))
            parts[ident] = dict(item=item["id"], index=index, answer=part["answer"], section=item["section"],
                                era=item["era"], star=item["star"])
    return parts


# ---- メニューと問題ID --------------------------------------------------------------------
SECTIONS = ["古代（縄文〜平安時代）", "中世（鎌倉〜室町時代）", "近世（安土桃山〜江戸時代）",
            "近代（明治〜昭和・戦前）", "現代（昭和・戦後〜現代）", "歴史重要史料のまとめ"]
SECTION_KEYS = ["ancient", "medieval", "early_modern", "modern", "contemporary", "sources"]
MENUS = {
    "history.eras.station": dict(label="時代の駅クイズ", category="eras", stamp="時代の駅", level=1,
                                 skill="history.eras.order"),
    "history.photos.era": dict(label="くらしの写真クイズ", category="photos", stamp="くらしの写真", level=2,
                               skill="history.photos.era"),
    "history.people.who": dict(label="人物カードクイズ", category="people", stamp="人物カード", level=3,
                               skill="history.people.who"),
}
for _key, _name in zip(SECTION_KEYS, SECTIONS):
    for _star in (True, False):
        _ident = "history.book." + _key + (".star" if _star else ".all")
        MENUS[_ident] = dict(label=f"本の問題：{_name}" + ("（★）" if _star else "（全部）"),
                             category="book_" + _key, stamp="本の問題", level=5 if _star else 6,
                             skill="history.book." + _key, section=_name, star_only=_star)
# ---- 時代たんけん（2027-01、いまの形） -------------------------------------------------------
# 時代を1つ選び、カードを見てからクイズに答える。初級は新しく書いた問題、中級・上級は本の問題が中心。
# 中級の本の問題は★（★が3つ未満の時代は全部）、上級は全部。本の問題が3つ未満の時代に、その級はない。
LEVELS = {1: ("beginner", "初級", 5, 0), 2: ("intermediate", "中級", 7, 5), 3: ("advanced", "上級", 9, 7)}  # 名前・問題数・本の問題の数
EXPLORE_MENUS = {
    "history.explore." + key: dict(label=f"時代たんけん（{label}）", category="explore_" + key, stamp="時代たんけん",
                                   level=level, level_label=label, count=count, book_count=book, skill="history.explore")
    for level, (key, label, count, book) in LEVELS.items()}


def base_question_ids(era):
    """初級の問題：前後の時代・時代の説明・写真・人物・ことばカード。"""
    index = ERA_INDEX[era]
    ids = ["history.eras.desc." + era]
    if index + 1 < len(ERA_IDS):
        ids.append("history.eras.next." + era)
    if index:
        ids.append("history.eras.prev." + era)
    ids += ["history.photo." + key for key in PHOTO_IDS if PHOTOS[key]["era"] == era]
    ids += ["history.person." + person["id"] for person in PEOPLE if person["era"] == era]
    return ids + ["history.word." + word["id"] for word in WORDS if word["era"] == era]


def book_level_ids(era, level, book_index):
    """その時代・級の本の問題。"""
    parts = [ident for ident, meta in book_index.items() if meta["era"] == era]
    if level == 2:
        star = [ident for ident in parts if book_index[ident]["star"]]
        parts = star if len(star) >= 3 else parts
    return parts if level >= 2 and len(parts) >= 3 else []


def explore_question_ids(era, level, book_index):
    # 駅名がヒントになりすぎないよう、前後2駅の写真・説明も比較対象にする。
    ids = set(base_question_ids(era)) | set(book_level_ids(era, level, book_index))
    i = ERA_INDEX[era]
    for other in ERA_IDS[max(0, i-2):i+3]:
        ids.add("history.eras.desc." + other)
        ids.update("history.photo." + key for key in PHOTO_IDS if PHOTOS[key]["era"] == other)
    return ids


# 時代ごとの本の問題の数（★・全部）。画面が、本を読みこむ前に級のボタンを出すために使う。
BOOK_ERA_COUNTS = {"jomon": (3, 3), "yayoi": (9, 16), "kofun": (2, 14), "asuka": (30, 36), "nara": (31, 36),
                   "heian": (39, 55), "kamakura": (41, 60), "muromachi": (58, 74), "azuchi": (30, 34),
                   "edo": (114, 146), "meiji": (91, 106), "taisho": (19, 27), "showa": (56, 75), "heisei": (2, 5)}


SKILLS = {"history.explore": "時代たんけん", "history.eras.order": "時代の名前と順番", "history.photos.era": "写真から時代を考える",
          "history.people.who": "時代の人物", **{"history.book." + k: "本の問題：" + n
                                                for k, n in zip(SECTION_KEYS, SECTIONS)}}


def correct_answer(ident, book_index):
    """問題IDから正解を決める。ブラウザーから届いた正誤は信じない。"""
    m = re.fullmatch(r"history\.eras\.(next|prev|desc)\.([a-z]+)", ident)
    if m:
        kind, era = m.groups()
        i = ERA_INDEX[era]
        if kind == "next":
            if i + 1 >= len(ERA_IDS):
                raise ValueError("no next station")
            return ERA_IDS[i + 1]
        if kind == "prev":
            if i == 0:
                raise ValueError("no previous station")
            return ERA_IDS[i - 1]
        return era
    m = re.fullmatch(r"history\.photo\.([a-z0-9_]+)", ident)
    if m:
        return PHOTOS[m.group(1)]["era"]
    m = re.fullmatch(r"history\.person\.([a-z]+)", ident)
    if m:
        if m.group(1) not in PERSON_IDS:
            raise ValueError("unknown person")
        return m.group(1)
    m = re.fullmatch(r"history\.word\.([a-z0-9]+)", ident)
    if m:
        if m.group(1) not in WORD_IDS:
            raise ValueError("unknown word")
        return m.group(1)
    if ident in book_index:
        return book_index[ident]["answer"]
    raise ValueError("unknown question")


def question_prompt(ident, book, book_index):
    """みまもり・問題ID検索用の、問題の文章（ふりがな記号なし）。"""
    m = re.fullmatch(r"history\.eras\.(next|prev|desc)\.([a-z]+)", ident)
    if m:
        kind, era = m.groups()
        e = ERAS[ERA_INDEX[era]]
        return {"next": f"{strip_ruby(e['name'])}駅の つぎの駅は？", "prev": f"{strip_ruby(e['name'])}駅の まえの駅は？",
                "desc": f"「{strip_ruby(e['line'])}」は どの時代？"}[kind]
    m = re.fullmatch(r"history\.photo\.([a-z0-9_]+)", ident)
    if m:
        return f"この写真は どの時代？（{strip_ruby(PHOTOS[m.group(1)]['caption'])}）"
    m = re.fullmatch(r"history\.person\.([a-z]+)", ident)
    if m:
        p = next(p for p in PEOPLE if p["id"] == m.group(1))
        return f"「{strip_ruby(p['line'])}」のは だれ？"
    m = re.fullmatch(r"history\.word\.([a-z0-9]+)", ident)
    if m:
        w = next(w for w in WORDS if w["id"] == m.group(1))
        return f"「{strip_ruby(w['line'])}」は なに？（{strip_ruby(w['name'])}）"
    meta = book_index[ident]
    item = next(i for i in book if i["id"] == meta["item"])
    part = item["parts"][meta["index"]]
    return strip_ruby(f"{item['id']} {part['label']} " + (part["q"] or item["stem"] or ""))


def all_question_ids(book_index):
    ids = [f"history.eras.next.{e}" for e in ERA_IDS[:-1]] + [f"history.eras.prev.{e}" for e in ERA_IDS[1:]]
    ids += [f"history.eras.desc.{e}" for e in ERA_IDS]
    ids += [f"history.photo.{k}" for k in PHOTO_IDS] + [f"history.person.{p}" for p in PERSON_IDS]
    ids += [f"history.word.{w}" for w in WORD_IDS]
    return ids + sorted(book_index)


def explore_menus_of(ident, book_index):
    """その問題が出る「時代たんけん」の級。"""
    meta = book_index.get(ident)
    if not meta:
        return list(EXPLORE_MENUS)
    return [menu for menu, info in EXPLORE_MENUS.items()
            if ident in book_level_ids(meta["era"], info["level"], book_index)]


def question_menu(ident, book_index):
    """まとめる前の版（OLD_VERSION）のメニュー。"""
    if ident.startswith("history.eras."):
        return ["history.eras.station"]
    if ident.startswith("history.photo."):
        return ["history.photos.era"]
    if ident.startswith("history.person."):
        return ["history.people.who"]
    meta = book_index[ident]
    key = SECTION_KEYS[SECTIONS.index(meta["section"])]
    return ["history.book." + key + ".all"] + (["history.book." + key + ".star"] if meta["star"] else [])


def catalog(book, book_index):
    def entry(kind, ident, payload):
        return dict(schema_version=1, source_app=SOURCE, content_version=VERSION,
                    entry_type=kind, entry_id=ident, payload=payload)
    for ident, label in SKILLS.items():
        yield entry("skill", ident, dict(skill_id=ident, label=label))
    names = list(EXPLORE_MENUS)
    for index, (ident, menu) in enumerate(EXPLORE_MENUS.items()):
        if menu["level"] >= 2 and not book:
            continue
        yield entry("menu", ident, dict(menu_id=ident, label=menu["label"], category_id=menu["category"],
            category_label="時代たんけん", difficulty_id=f"level{menu['level']}", difficulty_label=menu["level_label"],
            difficulty_order=menu["level"], progression_group_id="history.explore",
            next_menu_ids=names[index + 1:index + 2] if book else [],
            planned_question_count=menu["count"], question_count_default=menu["count"],
            estimated_duration_ms=120_000 + menu["count"] * 40_000, duration_basis="provisional",
            skill_ids=[menu["skill"]], age_min=1, age_max=100, is_active=True,
            selection_instructions=["時代を1つ選んで、カードを見る", f"クイズに{menu['count']}問答える"]))
    # まとめる前のメニュー（駅クイズ・写真クイズ・人物クイズ・本の問題）は、もう出さない。
    for ident, menu in MENUS.items():
        yield entry("menu", ident, dict(menu_id=ident, label=menu["label"], category_id=menu["category"],
            difficulty_id=f"level{menu['level']}", difficulty_order=menu["level"], is_active=False,
            planned_question_count=QUIZ_COUNT, question_count_default=QUIZ_COUNT, skill_ids=[menu["skill"]]))
    for ident in all_question_ids(book_index):
        menus = explore_menus_of(ident, book_index)
        if not menus:
            continue
        yield entry("question", ident, dict(question_id=ident, prompt=question_prompt(ident, book, book_index),
            label=question_prompt(ident, book, book_index), skill_ids=["history.explore"],
            question_family_id="history.explore", menu_ids=menus, assessment_method="automatic"))


# ---- 学習記録 ----------------------------------------------------------------------------
def build_records(raw, profile, book_index, assignment=None, now=None):
    attempt = UUID(raw["id"])
    menu_id = raw.get("menu")
    version = raw.get("content_version")
    era = raw.get("era")
    if version == VERSION and menu_id in EXPLORE_MENUS and era in ERA_INDEX:
        menu = EXPLORE_MENUS[menu_id]
        total = menu["count"]
        if menu["level"] >= 2 and not book_level_ids(era, menu["level"], book_index):
            raise ValueError("book unavailable")
        allowed_ids = explore_question_ids(era, menu["level"], book_index)
        allowed = allowed_ids.__contains__
    elif version == OLD_VERSION and menu_id in MENUS:
        menu, total, era = MENUS[menu_id], QUIZ_COUNT, None
        if menu_id.startswith("history.book.") and not book_index:
            raise ValueError("book unavailable")
        allowed = lambda ident: menu_id in question_menu(ident, book_index)
    else:
        raise ValueError("invalid attempt")
    lo, hi = parse(raw["started"]), parse(raw["ended"])
    status = raw.get("status")
    items = raw.get("questions")
    if (attempt.version != 4 or status not in ("completed", "abandoned") or not isinstance(items, list)
            or len(items) > total or not lo <= hi <= (now or datetime.now(timezone.utc)) + timedelta(minutes=5)):
        raise ValueError("invalid attempt")
    events = []

    def add(when, kind, payload, question=None, occurrence=None, segment=None):
        events.append((when, kind, payload, question, occurrence, segment))

    voice = raw.get("voice") is True
    start = dict(menu_id=menu_id, category_id=menu["category"], difficulty_id=f"level{menu['level']}",
                 planned_question_count=total, mode="challenge", **({"era_id": era} if era else {}),
                 settings_snapshot={"activity": menu["category"], "question_count": total,
                                    "read_aloud": voice, "speech_rate": raw.get("rate") if isinstance(
                                        raw.get("rate"), (int, float)) else None})
    if (assignment and raw.get("assignment") == assignment.get("plan_item_id")
            and menu_id == assignment.get("menu_id") and assignment.get("content_version") == version):
        start["plan_item_id"] = assignment["plan_item_id"]
    add(lo, "session_started", start)
    previous, correct, answered, seen = lo, 0, 0, set()
    for index, item in enumerate(items):
        ident = item.get("id")
        if not isinstance(ident, str) or ident in seen or not allowed(ident):
            raise ValueError("invalid question")
        seen.add(ident)
        right_answer = correct_answer(ident, book_index)
        options = item.get("options")
        if (not isinstance(options, list) or len(options) != 3 or len(set(options)) != 3
                or right_answer not in options or any(not isinstance(o, str) or len(o) > 80 for o in options)):
            raise ValueError("invalid options")
        shown = parse(item["shown"])
        if not previous <= shown <= hi:
            raise ValueError("invalid time")
        occurrence = str(uuid5(attempt, ident))
        add(shown, "item_presented", dict(presentation_kind="first", parent_occurrence_id=None, order=index + 1,
            answer_exposed_before=bool(era) and ident in book_index and raw.get("cold") is not True, choice_order=options), ident, occurrence)
        previous = shown
        choice = item.get("choice")
        if choice is None:
            if status == "completed" or index != len(items) - 1:
                raise ValueError("incomplete question")
            continue
        when = parse(item["answered"])
        method = item.get("input_method", "choice")
        if choice not in options or not shown <= when <= hi or method not in ("choice", "speech"):
            raise ValueError("invalid answer")
        previous = when
        right = choice == right_answer
        correct += int(right)
        answered += 1
        heard_before = item.get("heard_full") is True
        add(when, "response_submitted", dict(response_index=1, response_status="answered",
            assessment_method="automatic", is_correct=right, input_method=method,
            response_value={"choice": choice, "skill": menu["skill"]},
            support_before_response={"hint_count": 0, "explanation_seen": False, "answer_seen": False,
                                     "worked_example_seen": False, "parent_help": False,
                                     "read_aloud_finished": heard_before},
            answer_latency_ms=int((when - shown).total_seconds() * 1000)), ident, occurrence)
    if status == "completed" and answered != total:
        raise ValueError("invalid completion")
    intervals = raw.get("intervals")
    if not isinstance(intervals, list) or len(intervals) > 500:
        raise ValueError("invalid intervals")
    previous = lo
    for index, pair in enumerate(intervals):
        a, b = map(parse, pair)
        duration = round((b - a).total_seconds() * 1000)
        if not previous <= a < b <= hi or duration > 180_000:
            raise ValueError("invalid interval")
        previous = b
        add(b, "time_interval_closed", dict(start_at=iso(a), end_at=iso(b), active_ms=duration,
            timing_quality="complete", phase="other"), segment=str(uuid5(attempt, f"interval:{index}")))
    add(hi, "session_ended", dict(status=status, answered_count=answered, first_correct_count=correct))
    records = []
    for sequence, (when, kind, payload, question, occurrence, segment) in enumerate(
            sorted(events, key=lambda event: event[0]), 1):
        event = dict(schema_version=1, source_app=SOURCE, profile_id=profile, attempt_id=str(attempt),
                     event_id=str(uuid5(attempt, f"event:{sequence}")), app_version=APP_VERSION,
                     content_version=version, event_type=kind, occurred_at=iso(when), sequence=sequence,
                     question_id=question, occurrence_id=occurrence, segment_id=segment, payload=payload)
        event["event_hash"] = hashlib.sha256(json.dumps(event, sort_keys=True, ensure_ascii=False,
                                                        separators=(",", ":")).encode()).hexdigest()
        records.append(event)
    medal = None if status != "completed" else dict(
        source_app=SOURCE, profile_id=profile, attempt_id=str(attempt), category_key=menu["category"],
        category_label=menu["stamp"], stamp_char="歴", reading="れき", difficulty=f"level{menu['level']}",
        correct_count=correct, total_count=total, grade=medal_grade(correct, total), finished_at=iso(hi))
    return records, medal


PAGE = r"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>しゃかい・れきし｜ちょこまな</title>
<style>
:root{color-scheme:light;--ink:#2d2a26;--muted:#655c52;--paper:#faf6ee;--panel:#fffdf8;--edge:#dccdb6;--accent:#8c432d;--ok:#2f7a4f;--ng:#a3412c;font:17px/1.6 "Hiragino Sans","Noto Sans CJK JP",system-ui,sans-serif;color:var(--ink)}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--paper);padding:clamp(10px,2.5vw,24px);border-radius:18px}
h1,h2,h3,p,figure{margin:0}
rt{font-size:.5em;font-weight:500;color:#6b5c4c}
button{min-height:46px;font:inherit;font-weight:700;color:var(--ink);background:var(--panel);border:1px solid var(--edge);border-radius:13px;padding:6px 12px;cursor:pointer;touch-action:manipulation}
button:hover:not(:disabled){border-color:var(--accent)}
button:focus-visible,a:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #b85b2c;outline-offset:3px}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
button:disabled{opacity:.55;cursor:default}
a{color:var(--accent)}
header{display:flex;flex-wrap:wrap;align-items:flex-start;justify-content:space-between;gap:6px 14px;padding-bottom:8px;border-bottom:1px solid var(--edge)}
.brand{font-size:.78rem;color:var(--accent);font-weight:800;letter-spacing:.06em}
h1{font-size:clamp(1.4rem,4.6vw,2.1rem);line-height:1.25}
.audio{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px;font-size:.82rem;color:var(--muted)}
.audio label{display:inline-flex;align-items:center;gap:5px;min-height:40px}
.audio select{font:inherit;min-height:36px;border:1px solid var(--edge);border-radius:9px;background:var(--panel)}
#volume{width:clamp(70px,16vw,130px)}
.sync{display:flex;align-items:center;flex-wrap:wrap;gap:8px;min-height:30px;color:var(--muted);font-size:.78rem;margin:4px 0}
.sync button{min-height:32px;font-size:.78rem;padding:2px 9px}
h2{font-size:clamp(1.15rem,3.6vw,1.5rem);margin:6px 0 8px}
.menu-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}
.menu-grid button{display:flex;align-items:center;gap:10px;text-align:left;min-height:78px;padding:8px 10px}
.menu-grid .icon{display:grid;place-items:center;flex:0 0 46px;height:46px;border-radius:14px;background:#f2e3cf;color:var(--accent);font-size:1.35rem}
.menu-grid b{display:block;font-size:1rem;line-height:1.4}
.menu-grid small{display:block;color:var(--muted);font-weight:500;font-size:.76rem;line-height:1.4}
.menu-grid .last{display:block;font-size:.72rem;color:#7a5c19}
.step{display:inline-block;font-size:.7rem;font-weight:800;color:#fff;background:#9a6b3f;border-radius:6px;padding:0 6px;margin-right:4px}
h3.sub{font-size:1rem;margin:12px 0 4px;color:var(--accent)}
.words{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:8px;margin:6px 0}
.word{padding:8px 10px;border:1px solid var(--edge);border-radius:12px;background:var(--panel)}
.word b{display:block;font-size:1.05rem}
.word p{font-size:.95rem;line-height:1.9}
.word .src{font-size:.72rem;color:var(--muted)}
.levels{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0}
.levels button{flex:1 1 150px}
.levels button.done{border-color:var(--ok)}
.badges{font-size:.72rem;color:var(--ok);font-weight:800;white-space:nowrap}
#feedback .card{margin-top:6px;font-size:.95rem;line-height:1.9}
details.parents{margin-top:14px;border-top:1px solid var(--edge);padding-top:6px}
details.parents summary{cursor:pointer;font-weight:700;color:var(--accent);min-height:40px;padding:6px 0}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:6px 0}
.tools input{font:inherit;min-height:44px;border:1px solid var(--edge);border-radius:10px;padding:4px 8px;min-width:0;flex:1 1 220px}
.note{color:var(--muted);font-size:.82rem}
/* 路線図 */
.lengths{display:flex;height:22px;border-radius:11px;overflow:hidden;border:1px solid var(--edge);margin:4px 0 2px}
.lengths span{display:block;min-width:3px}
.length-labels{display:flex;justify-content:space-between;font-size:.72rem;color:var(--muted);margin-bottom:8px}
.line{list-style:none;margin:0;padding:0 0 0 6px;position:relative}
.line::before{content:"";position:absolute;left:25px;top:18px;bottom:18px;width:8px;border-radius:4px;background:linear-gradient(#9a6b3f,#c0483a 55%,#3a6ea8 75%,#a8507a)}
.line li{position:relative;margin:0 0 5px}
.line button{display:grid;grid-template-columns:40px 1fr auto;align-items:center;gap:8px;width:100%;text-align:left;background:transparent;border-color:transparent;min-height:50px;padding:3px 6px 3px 0}
.line button:hover{background:#fff8ec}
.dot{width:30px;height:30px;border-radius:50%;border:5px solid;background:#fff;justify-self:center;position:relative;z-index:1}
.st-name{font-size:1.15rem}
.st-start{font-size:.75rem;color:var(--muted);font-weight:500}
.done-mark{font-size:.75rem;color:var(--ok)}
/* 駅 */
.station-head{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.signboard{display:inline-flex;flex-direction:column;align-items:center;padding:6px 18px 4px;border-radius:12px;background:#fff;border:3px solid;min-width:170px}
.signboard .big{font-size:clamp(1.8rem,8vw,2.6rem);font-weight:900;line-height:1.3}
.signboard .small{font-size:.8rem;color:var(--muted)}
.neighbors{display:flex;justify-content:space-between;gap:8px;margin:8px 0}
.neighbors button{flex:1;min-width:0;font-size:.9rem}
.lead{font-size:clamp(1.05rem,3.4vw,1.25rem);line-height:2;margin:8px 0;padding:8px 12px;background:var(--panel);border:1px solid var(--edge);border-radius:12px}
.k.on{background:#ffe3a6;border-radius:4px;box-shadow:0 0 0 2px #ffe3a6}
.photos{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,220px),1fr));gap:8px;margin:8px 0}
.photo{margin:0;background:var(--panel);border:1px solid var(--edge);border-radius:12px;overflow:hidden}
.photo img{display:block;width:100%;aspect-ratio:4/3;object-fit:cover;background:#ece3d4}
.photo figcaption{padding:5px 8px 6px;font-size:.88rem;line-height:1.85}
.credit{display:block;font-size:.66rem;line-height:1.4;color:#857868;margin-top:2px;overflow-wrap:anywhere}
.people{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0}
.person{display:flex;align-items:center;gap:8px;padding:6px 10px;border:1px solid var(--edge);border-radius:12px;background:var(--panel);flex:1 1 230px}
.badge{display:grid;place-items:center;flex:0 0 42px;height:42px;border-radius:50%;color:#fff;font-weight:900;font-size:1.2rem}
.person p{font-size:.9rem;line-height:1.8}
/* クイズ */
.quiz-top{display:flex;justify-content:space-between;align-items:center;gap:8px}
.progress{font-weight:800;color:var(--accent)}
.pips{display:flex;gap:5px}
.pips i{width:14px;height:14px;border-radius:50%;border:2px solid var(--edge);background:#fff}
.pips i.ok{background:var(--ok);border-color:var(--ok)}
.pips i.ng{background:var(--ng);border-color:var(--ng)}
.pips i.now{border-color:var(--accent)}
#prompt{font-size:clamp(1.12rem,3.8vw,1.4rem);line-height:2.05;margin:8px 0;font-weight:700}
.announce{display:inline-block;background:#24384f;color:#fff;border-radius:8px;padding:0 9px;font-size:.8em;margin-right:6px}
#quiz-photo{margin:6px auto;max-width:560px}
#quiz-photo img{aspect-ratio:auto;max-height:min(40dvh,340px);object-fit:contain;background:#ece3d4}
.choices{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:8px 0;padding:0;list-style:none}
.choices.wide{grid-template-columns:1fr}
.choices button{width:100%;min-height:62px;font-size:clamp(1rem,3.6vw,1.2rem);line-height:1.6;padding:4px 6px}
.choices button.correct{background:#dcefdf;border-color:var(--ok);color:#174f31}
.choices button.wrong{background:#fbe6dd;border-color:var(--ng);color:#7d2d1c}
.choices button.cand{background:#fff1d6;border-color:#8a5b19}
.voice-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
#voice-status{font-size:.88rem;color:var(--muted)}
#voice-confirm{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:6px 0;padding:8px;border:1px solid #d7b77c;background:#fff7e6;border-radius:11px}
#feedback{margin:8px 0;padding:9px 12px;border-radius:12px;background:var(--panel);border:1px solid var(--edge);line-height:1.95}
#feedback.ok{border-color:var(--ok);background:#eef8f0}
#feedback.ng{border-color:var(--ng);background:#fdf0ea}
#feedback strong{font-size:1.1rem}
.refs{margin-top:6px;font-size:.88rem;color:#4f463c;line-height:1.75}
.refs b{color:var(--accent)}
.actions{display:flex;justify-content:flex-end;gap:8px;margin-top:6px}
.source-box{margin:6px 0;padding:8px 11px;border:1px solid #b9a88f;border-radius:10px;background:#fff;font-size:.92rem;line-height:1.85}
.figure-note{margin:6px 0;font-size:.85rem;color:#5a4f43;background:#f3ead9;border-radius:9px;padding:5px 9px}
.blank{display:inline-block;min-width:2.4em;text-align:center;border-bottom:3px solid var(--accent);color:var(--accent);font-weight:900}
.blank.other{border-bottom-color:#cbbba2;color:#8d7d68;font-weight:600}
/* 本 */
.seg{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}
.seg button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff}
.booklist{margin:8px 0}
.booklist details{border-bottom:1px solid var(--edge);padding:4px 0}
.booklist summary{cursor:pointer;min-height:40px;padding:6px 0;font-size:.92rem}
.booklist .ans{color:var(--ok);font-weight:700}
/* 江戸と今 */
.edo-tabs{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}
.edo-tabs button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff}
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.side{min-width:0;border:1px solid var(--edge);border-radius:12px;overflow:hidden;background:var(--panel)}
.era-tag{background:#efdfc8;padding:3px 9px;color:#643c24;font-size:.82rem;font-weight:800}
.side:nth-child(2) .era-tag{background:#dde9e0;color:#35594b}
.half{position:relative;aspect-ratio:1;overflow:hidden;background:#ecdfca}
.half img{display:block;width:200%;height:100%;max-width:none;position:absolute;left:0;top:0}
.side:nth-child(2) .half img{left:-100%}
.side figcaption{padding:6px 8px;font-weight:800;font-size:.92rem}
.fact{margin-top:8px;padding:8px 10px;border-left:4px solid #c68345;background:#f8e8ce;border-radius:0 9px 9px 0}
/* メダル */
#medal{width:min(370px,calc(100% - 26px));padding:18px;border:1px solid var(--edge);border-radius:19px;background:#fffef6;text-align:center;box-shadow:0 12px 40px #3a2a1a45}
#medal::backdrop{background:#2d231a80}
body:has(#medal[open]){min-height:390px}
.stamp{display:grid;place-content:center;width:110px;height:110px;margin:8px auto;border:5px double;border-radius:50%;line-height:1.1}
.stamp b{font-size:40px}
.stamp.gold{background:radial-gradient(circle at 28% 18%,#fff9cf,#f5d361 49%,#c38d1d);border-color:#bd8c26;color:#69470a}
.stamp.silver{background:radial-gradient(circle at 28% 18%,#fff,#d8e0e8 53%,#9aa8b8);border-color:#9aa9b8;color:#3d5266}
.stamp.bronze{background:radial-gradient(circle at 28% 18%,#fff3e2,#d99c6e 53%,#a4653d);border-color:#ad7044;color:#60391e}
.stamp.white{background:radial-gradient(circle at 28% 18%,#fff,#f8f9fb 53%,#d7dde2);border-color:#aebdc5;color:#4c5b6a}
#medal-status{font-size:.84rem;color:var(--muted)}
footer{margin-top:14px;padding-top:6px;border-top:1px solid var(--edge);font-size:.72rem;color:var(--muted)}
@media(max-width:560px){
 .menu-grid{grid-template-columns:1fr}
 .choices{grid-template-columns:1fr}
 .choices button{min-height:54px}
 .pair{gap:5px}
}

:root{--ink:#193a44;--muted:#526976;--paper:#f4f7f4;--panel:white;--edge:#cededb;--accent:#075f62}
body{max-width:1000px;margin:auto}
button{box-shadow:0 2px 0 #183e4512}
button.primary rt,.rail rt{color:inherit}
.rail{background:#103e4b;color:white;border-radius:18px;padding:14px 18px 0;margin:8px 0 14px;overflow:hidden}
.rail small,.deck small{display:block;font-size:.78rem;font-weight:500}
.rail svg{display:block;width:100%;height:74px}
.rail b{font-size:1.2rem}
.rail g.train{animation:arrive .75s ease-out}
@keyframes arrive{from{transform:translateX(-245px)}}
@media(prefers-reduced-motion:reduce){.rail g.train{animation:none}}
#menu-grid,.deck{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:10px 0}
#menu-grid button{flex-wrap:wrap;align-content:center;gap:6px 10px;min-height:94px}
#menu-grid .icon{background:#dcf2ea;border-radius:50%}
#menu-grid button:nth-child(3n+2) .icon{background:#ffebc8}
#menu-grid button:nth-child(3n) .icon{background:#e1ebfc}
#menu-grid .today{grid-column:1/-1;background:#fff4cd;min-height:58px}
#menu-grid small{margin-top:4px}
.rowH{display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin:8px 0}
.rowH strong{flex:1}
.deck button{min-width:0;text-align:left;padding:13px;overflow-wrap:anywhere;border-top:4px solid var(--stripe,#409893)}
.deck small{color:#43606a;margin-top:5px}
.deck button.chosen,.rowH button.chosen{background:#d7f2e7;border-color:#138579}
#exp-body .lead,.story{padding:13px;background:white;border:1px solid var(--edge);border-radius:15px;margin:10px 0;font-size:1.05rem}
#exp-body figure{max-width:450px;margin:8px auto}
#exp-body .photo img{height:clamp(130px,28vh,255px);object-fit:contain}
#exp-body .deck .photo img{height:115px}
#exp-body .deck figure{margin:2px}
#exp-body .deck .credit{font-size:.64rem}
#exp-body .deck article{min-width:0}
#exp-body article button{width:100%}
#exp-body .reply{background:#dbf3e8;padding:13px;border-radius:14px;margin:10px 0}
#exp-body .retryH{background:#ffedcf}
#exp-body .primary{width:100%;margin:5px 0}
.trackH{display:flex;gap:4px;align-items:center;margin:12px 0;flex-wrap:wrap}
.trackH span{padding:6px 9px;border-radius:9px;background:#dcebe9;border-bottom:4px solid #8aa9aa}
.trackH .onH{background:#ffd988;border-color:#b97c22}
#townH{background:linear-gradient(#c7e9f3,#fdf2d7 27%,#c1dfb9 28%,#accda1 72%,#9bcfdf 73%);padding:14px;border-radius:18px}
#townH button{text-align:center;background:#fffaf0;box-shadow:0 5px #987557;border:0}
#townH button:nth-child(odd){transform:translateY(-5px)}
#townH b{display:block;font-size:2rem}
#exp-body progress{accent-color:#108475;width:100%}
@media(max-width:540px){#menu-grid button{display:block;padding:9px}#menu-grid .icon{width:36px;height:36px;margin-bottom:5px}#menu-grid b{font-size:.94rem}.deck button{padding:9px}.rail{padding:12px 12px 0}.rowH button{padding:6px 9px}}

#exp-body .half{cursor:crosshair;touch-action:manipulation}
#exp-body .half:focus-visible{outline:4px solid #075f62;outline-offset:-4px}
.pinH,.markH{display:block;position:absolute;border:3px solid white;border-radius:50%;transform:translate(-50%,-50%);pointer-events:none}
.pinH{width:15px;height:15px;background:#1679c1;box-shadow:0 1px 4px #152f58}
.markH{width:22%;aspect-ratio:1;border-color:#fc8832;box-shadow:0 0 0 2px white,inset 0 0 0 1px white}

</style>
</head>
<body>
<header>
  <div><p class="brand">ちょこまな　しゃかい・れきし</p><h1 id="title">じだいの えき</h1></div>
  <div class="audio" role="group" aria-label="よみあげ">
    <label><input id="voice" type="checkbox" checked>よみあげ</label>
    <label>はやさ <select id="rate"></select></label>
    <label>おおきさ <input id="volume" type="range" min="0" max="100" value="100"></label>
  </div>
</header>
<div class="sync"><span id="connection" role="status"></span><button id="retry" type="button" hidden>もう一度つなぐ</button></div>

<button type="button" id="homeH" hidden>⌂ ホーム</button>
<section id="v-exp" hidden><div id="exp-body"></div></section>
<section id="v-menu">
  <div id="rail-head"></div>
  <div class="menu-grid" id="menu-grid"></div>
  <details class="parents">
    <summary>おうちの人へ</summary><p id="trip-report" class="note"></p>
    <p class="note">本の問題・問題IDでの確認・ログの保存は、ここから行います。問題IDで開いた問題は「確認モード」で、学習記録には残しません。</p>
    <div class="tools"><input id="lookup-id" placeholder="問題ID（例：history.book.312.1）" autocomplete="off"><button id="lookup-go" type="button">問題IDで開く</button></div>
    <p id="lookup-msg" class="note" role="status"></p>
    <div class="tools">
      <button id="open-book" type="button">本の問題と答えの一覧</button>
      <button id="export-log" type="button">UI・通信ログを保存</button>
      <button id="export-records" type="button">学習記録（端末内）を保存</button>
    </div>
  </details>
</section>

<section id="v-line" hidden>
  <h2>じだいの えき（{路線図|ろせんず}）</h2>
  <p class="note" id="line-note"></p>
  <div class="lengths" id="lengths" aria-hidden="true"></div>
  <div class="length-labels"><span id="len-left"></span><span id="len-right"></span></div>
  <ul class="line" id="line"></ul>
</section>

<section id="v-station" hidden>
  <div class="station-head">
    <div class="signboard" id="sign"><span class="small" id="sign-start"></span><span class="big" id="sign-name"></span><span class="small" id="sign-reading"></span></div>
    <button id="station-read" type="button">🔊 よむ</button>
  </div>
  <p class="lead" id="station-line"></p>
  <label id="cold-label" hidden><input type="checkbox" id="cold"> {中級|ちゅうきゅう}・{上級|じょうきゅう}は {本|ほん}の カードを {見|み}ずに とく</label>
  <div class="levels" id="station-levels"></div>
  <p class="note">★ 8わり いじょう せいかい　↻ もういちど やってみよう</p>
  <p class="note" id="station-msg" role="status"></p>
  <div class="rowH" id="station-trip"></div>
  <div class="photos" id="station-photos"></div>
  <div class="people" id="station-people"></div>
  <h3 class="sub" id="words-head">ことばカード</h3>
  <div class="words" id="station-words"></div>
  <div class="tools" id="station-extra"></div>

  <div class="neighbors"><button id="go-prev" type="button"></button><button id="go-line" type="button">{路線図|ろせんず}</button><button id="go-next" type="button"></button></div>
</section>

<section id="v-study" hidden>
  <h2 id="study-title"></h2>
  <p class="note">クイズの まえに、カードを {読|よ}もう。【　】の ことばが、クイズに {出|で}るよ。</p>
  <div class="words" id="study-cards"></div>
  <div class="tools"><button id="study-read" type="button">🔊 よむ</button><button id="study-start" type="button" class="primary">クイズを はじめる ▶</button></div>
</section>

<section id="v-quiz" hidden>
  <div class="quiz-top"><span class="progress" id="quiz-progress"></span><span class="pips" id="pips"></span></div>
  <p id="lookup-banner" class="note" hidden>{確認|かくにん}モード（{学習記録|がくしゅうきろく}には のこりません）</p>
  <div id="book-context"></div>
  <p id="prompt"></p>
  <figure class="photo" id="quiz-photo" hidden><img alt=""><figcaption><span class="credit"></span></figcaption></figure>
  <ul class="choices" id="choices"></ul>
  <div class="voice-row" id="voice-row">
    <button id="mic" type="button">🎙 {声|こえ}で こたえる</button>
    <button id="quiz-read" type="button">🔊 もう{一度|いちど} きく</button>
    <span id="voice-status" role="status"></span>
  </div>
  <div id="voice-confirm" hidden>
    <span id="voice-heard"></span>
    <button id="voice-accept" type="button" class="primary">この{答|こた}えで {回答|かいとう}する</button>
    <button id="voice-again" type="button">もう{一度|いちど} しゃべる</button>
  </div>
  <div id="feedback" hidden></div>
  <div class="actions"><button id="next" type="button" class="primary" hidden></button></div>
</section>

<section id="v-book" hidden>
  <h2>{本|ほん}の{問題|もんだい}（おうちの{人|ひと}と いっしょに）</h2>
  <p class="note" id="book-msg"></p>
  <div id="book-ui" hidden>
    <p class="note">{範囲|はんい}を えらぶ</p>
    <div class="seg" id="book-sections"></div>
    <div class="seg" id="book-star"></div>
    <div class="tools"><button id="book-start" type="button" class="primary" hidden>5{問|もん} チャレンジ</button><button id="book-list-toggle" type="button">{問題|もんだい}と{答|こた}えの{一覧|いちらん}</button></div>
    <div class="booklist" id="book-list" hidden></div>
  </div>
</section>

<section id="v-edo" hidden>
  <h2>{江戸|えど}と いまの {東京|とうきょう}</h2>
  <div class="edo-tabs" id="edo-tabs"></div>
  <div class="edo-tabs" id="edo-examples"></div>
  <h3 id="edo-title"></h3>
  <div class="pair" id="edo-pair">
    <figure class="side"><p class="era-tag">{江戸|えど}（むかし）</p><div class="half"><img alt=""></div><figcaption></figcaption></figure>
    <figure class="side"><p class="era-tag">{東京|とうきょう}（いま）</p><div class="half"><img alt=""></div><figcaption></figcaption></figure>
  </div>
  <p class="fact"><strong>へぇー！</strong> <span id="edo-fact"></span></p>
  <div class="tools"><button id="edo-read" type="button">🔊 よむ</button></div>
  <details><summary class="note">{博物館|はくぶつかん}で{見|み}るとき・{参考資料|さんこうしりょう}</summary><p id="edo-museum" class="note"></p><div id="edo-sources" class="note"></div></details>
</section>

<dialog id="medal" aria-labelledby="medal-title">
  <h2 id="medal-title"></h2>
  <div class="stamp" id="medal-stamp"><b>歴</b><small></small></div>
  <p id="medal-score"></p>
  <p id="medal-status" role="status"></p>
  <div class="tools" style="justify-content:center">
    <button id="medal-retry" type="button" hidden>もう{一度|いちど} {保存|ほぞん}する</button>
    <button id="medal-again" type="button">もう{一度|いちど}</button>
    <button id="medal-close" type="button" class="primary">メニューへ</button>
  </div>
</dialog>

<footer>
  <p>{写真|しゃしん}は Wikimedia Commons のもので、{写真|しゃしん}ごとに{撮影者|さつえいしゃ}とライセンスを{表示|ひょうじ}しています。{江戸|えど}と いまの{絵|え}は{学習用|がくしゅうよう}の{再現|さいげん}イメージです。{時代|じだい}の{始|はじ}まりの{年|とし}は、{教科書|きょうかしょ}などで よく{使|つか}われる{目安|めやす}です（{弥生時代|やよいじだい}などは、もっと{前|まえ}とする{説|せつ}もあります）。</p>
</footer>

<script>
"use strict";
const $ = id => document.getElementById(id);
const PREFIX = "chokomana-history-v1:";
const IDLE = 180000;
const RATES = [["{速|はや}い",1.24],["やや{速|はや}い",1.12],["ふつう",1],["やや{遅|おそ}い",.88],["{遅|おそ}い",.76]];
const time = () => new Date().toISOString();
const uuid = () => crypto.randomUUID();
function load(key){ try { return JSON.parse(localStorage.getItem(PREFIX+key)); } catch { return null; } }
function save(key,value){ try { localStorage.setItem(PREFIX+key,JSON.stringify(value)); return true; } catch { return false; } }
const device = load("device") || [...crypto.getRandomValues(new Uint8Array(32))].map(v=>v.toString(16).padStart(2,"0")).join("");
let storageWorks = save("device",device);
let args, D, profile = null, owner = "local", cache = null, pending = null, hello = "waiting";
let view = "menu", quiz = null, station = 0, lastGoTop = null, medalInfo = null, pendingLogs = [];
let activeSince = null, lastActivity = 0, idleTimer = null, edoCurrent = null;
let bookSection = 0, bookStar = true, bookRequested = false, waitingLookup = null;
const settings = Object.assign({voice:true, rate:1, volume:100}, load("settings") || {});

// ---------- ふりがなと読み上げ ----------
function esc(s){ return String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]); }
function ruby(text){ return esc(text).replace(/\{([^|{}]+)\|([^{}]+)\}/g,"<ruby>$1<rt>$2</rt></ruby>"); }
function plain(text){ return String(text).replace(/\{([^|{}]+)\|[^{}]+\}/g,"$1"); }
function spoken(text){ return String(text).replace(/\{[^|{}]+\|([^{}]+)\}/g,"$1"); }
function rubyAll(root=document){
  for (const el of root.querySelectorAll("h2,button,p.note,label,summary,footer p,.era-tag,#voice-confirm span")) {
    if (el.children.length === 0 && /\{[^|{}]+\|[^{}]+\}/.test(el.textContent)) el.innerHTML = ruby(el.textContent);
  }
}
// 文章を「、」「。」で区切り、読んでいるところをカラオケのように光らせる。
function speakable(el, text, prefix=""){
  const parts = String(text).match(/[^、。！？]+[、。！？]?/g) || [String(text)];
  el.innerHTML = prefix + parts.map(p=>`<span class="k" data-say="${esc(spoken(p))}">${ruby(p)}</span>`).join("");
}
const synth = window.speechSynthesis;
const canSpeak = Boolean(synth && window.SpeechSynthesisUtterance);
let speakToken = 0;
function bestVoice(){
  const voices = synth?.getVoices?.() || [];
  const q = v => (/natural|neural|premium|enhanced|高品質|拡張/i.test(v.name+v.voiceURI)?100:0)+(/google|nanami|kyoko|otoya|日本語/i.test(v.name)?12:0)+(v.default?1:0);
  return voices.filter(v=>/^ja(?:[-_]|$)/i.test(v.lang)).sort((a,b)=>q(b)-q(a))[0];
}
function stopSpeech(){ speakToken++; synth?.cancel(); document.querySelectorAll(".k.on").forEach(e=>e.classList.remove("on")); }
function speakEl(els, done){
  // els: 光らせる要素のならび。最後まで読んだら done(true)。
  stopSpeech();
  const spans = els.flatMap(el=>[...el.querySelectorAll(".k")]);
  if (!canSpeak || !settings.volume || !spans.length) { done?.(false); return; }
  const token = ++speakToken, voice = bestVoice(), started = performance.now();
  let i = 0;
  const next = () => {
    if (token !== speakToken) return;
    spans.forEach(s=>s.classList.remove("on"));
    if (i >= spans.length) { diagnostic("speech",{outcome:"end",ms:Math.round(performance.now()-started),chunks:spans.length}); done?.(true); return; }
    const span = spans[i++], u = new SpeechSynthesisUtterance(span.dataset.say);
    if (voice) u.voice = voice;
    u.lang = voice?.lang.replace("_","-") || "ja-JP";
    u.rate = settings.rate; u.volume = settings.volume/100;
    span.classList.add("on");
    u.onend = next;
    u.onerror = e => { if (token===speakToken) { diagnostic("speech",{outcome:"error",code:String(e.error||"").slice(0,30)}); spans.forEach(s=>s.classList.remove("on")); done?.(false); } };
    synth.resume?.(); synth.speak(u);
  };
  diagnostic("speech",{outcome:"start",chunks:spans.length,rate:settings.rate});
  next();
}
function autoSpeak(els, done){ if (settings.voice) speakEl(els, done); else done?.(false); }

// ---------- ログ（画面・通信） ----------
function diagnostic(event, data={}){
  const row = {at:time(), event, view, ...data};
  try { const rows = load("ui-log") || []; rows.push(row); save("ui-log", rows.slice(-400)); } catch {}
  pendingLogs.push(Object.fromEntries(Object.entries(row).filter(([k])=>/^[a-z_]{1,24}$/.test(k)).slice(0,16)));
  if (pendingLogs.length > 300) pendingLogs = pendingLogs.slice(-300);
}
function flushLogs(force=false){
  if (!profile || pending || !pendingLogs.length) return;
  if (!force && pendingLogs.length < 25) return;
  const rows = pendingLogs.splice(0, 300);
  send("log",{profile, rows, build:args.build}, rows);
}

// ---------- Streamlit とのやりとり ----------
function post(type, values={}){ parent.postMessage({isStreamlitMessage:true,type:"streamlit:"+type,...values},"*"); }
function send(action, extra={}, logRows=null){
  if (pending) return false;
  const id = uuid();
  pending = {id, action, started:performance.now(), logRows, timer:setTimeout(()=>{
    diagnostic("request",{operation:action,outcome:"timeout",ms:26000});
    if (pending?.logRows) pendingLogs.unshift(...pending.logRows);
    pending = null; hello = "retry";
    if (action==="sync" && medalInfo?.mode==="saving") setMedal("retry");
    if (action==="hello" && !cache) selectOwner("local");
    updateConnection();
  },26000)};
  post("setComponentValue",{value:{id, action, device, ...extra}, dataType:"json"});
  return true;
}
function updateConnection(){
  const waiting = cache?.queue.length || 0;
  const text = profile ? (hello==="relink" ? "ちょこまなから開き直すと、学習記録を保存できます。"
      : hello==="invalid" ? "保存できない記録があります（ログを保存できます）。"
      : waiting ? (hello==="retry" ? `保存できませんでした（${waiting}件）。もう一度つなげます。` : `保存まち ${waiting}件`) : "ちょこまなと連携中")
    : ({waiting:"じゅんび中…", invalid_ticket:"起動リンクを確認できません。ちょこまなから開き直してください。",
        retry:"通信を確認できません。この端末で学習できます。", local:"この端末に学習記録を残します。"}[hello] || "");
  $("connection").textContent = text + (storageWorks ? "" : " ブラウザーを閉じると記録が消えます。");
  $("retry").hidden = !(["retry","invalid_ticket"].includes(hello) || (profile && waiting));
  $("retry").disabled = !!pending;
}
function selectOwner(next){
  if (cache && next === owner) return;
  owner = next; loadTrip();
  cache = load("records:"+owner) || {queue:[], history:[]};
  updateConnection();
}
function persist(){ if (cache) { storageWorks = save("records:"+owner, cache); updateConnection(); } }
function sync(){
  if (profile && cache?.queue.length && !pending) { send("sync",{profile, attempt:cache.queue[0]}); updateConnection(); return true; }
  return false;
}
window.addEventListener("message", event => {
  if (event.source !== parent || event.data?.type !== "streamlit:render") return;
  const first = !args;
  args = event.data.args;
  if (first) init();
  const goTop = args.go_top || 0;
  if (lastGoTop === null) lastGoTop = goTop;
  else if (goTop !== lastGoTop) { lastGoTop = goTop; leaveQuiz(); show("menu"); }
  if (args.book && view === "book") drawBook();
  if (args.book && waitingExplore) { const w = waitingExplore; waitingExplore = null; if (view === "station" && station === w.index) setTimeout(()=>startExplore(w.index, w.level), 0); }
  if (args.book && waitingLookup) { const id = waitingLookup; waitingLookup = null; setTimeout(()=>openLookup(id), 0); }
  const ack = args.ack;
  if (ack && ack.id === pending?.id) {
    const action = pending.action;
    diagnostic("request",{operation:action,outcome:ack.status,stage:ack.stage,code:ack.http_status||null,
      db_code:ack.db_code||null,failure:ack.failure||null,ms:Math.round(performance.now()-pending.started),server_ms:ack.server_ms});
    clearTimeout(pending.timer);
    const sent = pending; pending = null;
    if (action === "hello") {
      hello = ack.status; profile = args.profile || null;
      selectOwner(profile || "local"); if(view==="menu")drawMenu();
      if (waitingLookup && !args.book && !bookRequested) { bookRequested = true; send("book"); }
      if (args.catalog_status) diagnostic("catalog",args.catalog_status);
      if (!sync()) flushLogs(true);
    } else if (action === "sync") {
      hello = ack.status === "saved" ? "linked" : ack.status;
      if (ack.status === "saved") {
        cache.queue = cache.queue.filter(item=>item.id !== ack.attempt_id);
        if (medalInfo?.id === ack.attempt_id) setMedal(ack.medal_saved ? "saved" : "done");
        persist(); if (!sync()) flushLogs(true);
      } else if (ack.status === "invalid") {
        cache.rejected = [...(cache.rejected||[]), cache.queue.shift()].slice(-20); persist();
        if (medalInfo?.mode==="saving") setMedal("invalid");
      } else if (medalInfo?.mode==="saving") setMedal(ack.status==="relink" ? "relink" : "retry");
    } else if (action === "log") {
      if (ack.status !== "logged" && sent.logRows) pendingLogs.unshift(...sent.logRows.slice(0, 300-pendingLogs.length));
    } else if (action === "book") {
      if (ack.status !== "book_ready") { drawBook(ack.status); if (waitingExplore) { waitingExplore = null; $("station-msg").textContent = "本の問題を開けませんでした。おうちの人に知らせてください。"; } }
    }
  }
  updateConnection();
});
function resize(){ post("setFrameHeight",{height:Math.ceil(document.body.getBoundingClientRect().height)+4}); }

// ---------- 写真（bin から必要な部分だけ読む） ----------
const photoUrls = new Map(); let wholeBin = null;
function binUrl(){ return new URL("../../app/static/"+D.photo_bin, location.href).href; }
async function photoBytes([offset,length]){
  if (wholeBin) return (await wholeBin).slice(offset, offset+length);
  const started = performance.now();
  const r = await fetch(binUrl(), {headers:{Range:`bytes=${offset}-${offset+length-1}`}});
  if (r.status === 206) { const b = await r.arrayBuffer(); diagnostic("photo",{outcome:"range",bytes:length,ms:Math.round(performance.now()-started)}); return b; }
  if (!r.ok) throw new Error("photo "+r.status);
  diagnostic("photo",{outcome:"whole_file",code:r.status,ms:Math.round(performance.now()-started)});
  wholeBin = r.arrayBuffer();
  return (await wholeBin).slice(offset, offset+length);
}
function photoUrl(p){
  const key = p.bin.join(":");
  if (!photoUrls.has(key)) photoUrls.set(key, photoBytes(p.bin).then(b=>URL.createObjectURL(new Blob([b],{type:p.type||"image/jpeg"})))
    .catch(e=>{ photoUrls.delete(key); diagnostic("photo",{outcome:"error",code:String(e.message).slice(0,40)}); return null; }));
  return photoUrls.get(key);
}
function setImg(img, p){
  const want = p.bin.join(":"); img.dataset.want = want; img.removeAttribute("src");
  photoUrl(p).then(u=>{ if (u && img.dataset.want===want) { img.src = u; img.onload = resize; } });
}
function photoFigure(p, withCaption=true){
  const f = document.createElement("figure"); f.className = "photo";
  const img = document.createElement("img"); img.alt = plain(p.caption); img.loading = "lazy"; setImg(img, p);
  const cap = document.createElement("figcaption");
  if (withCaption) { const s = document.createElement("span"); speakable(s, p.caption); cap.append(s); }
  const c = document.createElement("a"); c.className = "credit"; c.href = p.page; c.target = "_blank"; c.rel = "noopener noreferrer";
  c.textContent = `${p.credit || "Wikimedia Commons"}（${p.license}）`;
  cap.append(c); f.append(img, cap); return f;
}

// ---------- 画面の切りかえ ----------
const TITLES = {exp:"たび",menu:"れきしタイムトレイン", line:"じだいの えき", station:"時代たんけん", study:"カードを 読もう", quiz:"クイズ", book:"本の問題", edo:"江戸と いま"};
function show(next){
  stopSpeech(); stopListening();
  view = next;
  $("homeH").hidden=next==="menu";
  if(next!=="station")waitingExplore=null;
  for (const v of Object.keys(TITLES)) $("v-"+v).hidden = v !== next;
  $("title").textContent = TITLES[next];
  if (next === "menu") drawMenu();
  if (next === "line") drawLine();
  diagnostic("view",{to:next});
  window.scrollTo?.(0,0); resize();
}
// ---------- 時代たんけん（級と進みぐあい） ----------
const LEVEL_MENUS = () => Object.entries(D.explore).sort((a,b)=>a[1].level-b[1].level).map(([id,m])=>({id,...m}));
function levelMenu(level){ return LEVEL_MENUS().find(m=>m.level===level); }
function exploreDone(era, level){ const id = levelMenu(level).id; return (cache?.history || []).some(r=>r.menu===id && r.era===era); }
// 中級は★の問題（★が3つ未満の時代は全部）、上級は全部。本の問題が3つ未満の時代に、その級はない。
function bookCount(era, level){
  const [star, all] = D.book_counts[era] || [0,0];
  const n = level===2 ? (star>=3 ? star : all) : all;
  return level>=2 && n>=3 ? n : 0;
}
function levelExists(era, level){ return level===1 || (args.book_ready && bookCount(era, level)>0); }
function assignedLevel(){ const m = args.assignment?.plan_item_id && D.explore[args.assignment.menu_id]; return m ? m.level : 0; }
function levelOpen(era, level){ return level===1 || exploreDone(era, level-1) || assignedLevel()===level; }
// つぎに やる ところ：「きょうやること」で出た級があればその級。なければ、初級を全部の時代→中級→上級の順。
function nextTarget(){
  const want = assignedLevel();
  for (const level of want ? [want] : [1,2,3]) {
    const i = D.eras.findIndex(e=>levelExists(e.id, level) && !exploreDone(e.id, level) && (want || levelOpen(e.id, level)));
    if (i >= 0) return {index:i, level};
  }
  return want ? {index:D.eras.findIndex(e=>levelExists(e.id, want)), level:want} : null;
}
function levelMark(era,l){
  const rows=(cache?.history||[]).filter(r=>r.era===era&&r.menu===levelMenu(l).id);
  return rows.some(r=>r.total>0&&r.correct/r.total>=.8)?"★":rows.length?"↻":"";
}
function badges(era){ return [1,2,3].filter(l=>levelExists(era,l) && exploreDone(era,l)).map(l=>levelMenu(l).level_label[0]+levelMark(era,l)).join(" "); }
// 旅の記録は学習者ごとに保存。正式なチャレンジの採点とは分離する。
let bag, atlas, shelf="all", pageNo=0;
const dayH=86400000, byEra=id=>D.eras.find(e=>e.id===id);
const eraH=id=>byEra(id).name+"{時代|じだい}";
const positionH=c=>eraIds().indexOf(c.era);
const allH=()=>Object.values(atlas);
function loadTrip(){
  bag=load("trip2:"+owner)||{found:{},quests:{},routes:{},games:0,places:{}};
  atlas={};
  for(const [kind,rows] of [["person",D.people],["word",D.words],["photo",Object.values(D.photos)],["era",D.eras]]){
    for(const x of rows){
      const key=kind==="era"?"era_"+x.id:x.key||x.id;
      atlas[key]={key,kind,era:x.era||x.id,name:x.name||x.caption.split(/[。！]/)[0],line:x.line||x.caption,pic:x.key?x:null};
    }
  }
}
function keepH(){
  if(!save("trip2:"+owner,bag)) $("connection").textContent="このたびの きろくを ほぞんできません。";
}
function noteH(c,ok,skill){
  const r=bag.found[c.key] ||= {n:0,wins:0,due:0,skills:[]};
  if(typeof ok==="boolean"){
    const now=Date.now();
    r.n++;
    if(ok){
      if(!r.skills.includes(skill)) r.skills.push(skill);
      if(!r.wins || now>=r.due){
        r.wins++;
        r.due=now+dayH*[1,3,7,14,30][Math.min(4,r.wins-1)];
      }
    }else{r.wins=0;r.due=now+90000}
    r.last=ok;
  }
  keepH();
}
function starsH(c){
  const r=bag.found[c.key];
  return !r?"◇":r.wins>=2?"👑":r.wins?"★":r.n?"↻":"☆";
}
function dueH(){return allH().filter(c=>bag.found[c.key]?.n && bag.found[c.key].due<=Date.now()).sort((a,b)=>bag.found[a.key].due-bag.found[b.key].due)}
function elH(tag,parent,cls="",label=""){
  const node=document.createElement(tag);node.className=cls;node.innerHTML=ruby(label);parent.append(node);return node;
}
function btnH(parent,label,fn,cls=""){
  const b=elH("button",parent,cls,label);b.type="button";b.onclick=()=>{wake();fn()};return b;
}
function railH(parent,title,sub,i=0){
  const box=elH("div",parent,"rail");
  elH("b",box,"",title);elH("small",box,"",sub);
  const x=10+Math.min(14,i)*16;
  box.insertAdjacentHTML("beforeend",'<svg aria-hidden="true" viewBox="0 0 360 74"><circle cx="305" cy="23" r="17" fill="#ffd486"/><path d="M0 52L66 14L111 44L164 20L231 51L274 33L360 55V64H0Z" fill="#40737a"/><path d="M0 53Q78 29 176 51T360 40V65H0Z" fill="#689e91"/><path stroke="#e6d5b9" stroke-width="4" d="M0 63H360"/><path stroke="#fff0ca" stroke-width="3" stroke-dasharray="4 7" d="M0 68H360"/><g transform="translate('+x+',0)"><g class="train"><path fill="#fff6da" d="M0 56V30Q0 23 7 23H92Q103 23 113 40L117 49Q120 56 112 56Z"/><path stroke="#eb6746" stroke-width="5" d="M0 48H116"/><path stroke="#194858" stroke-width="9" stroke-dasharray="12 5" d="M6 35H104"/><path stroke="#163a48" stroke-width="3" d="M56 23V56"/><g fill="#162f3e"><circle cx="15" cy="57" r="5"/><circle cx="43" cy="57" r="5"/><circle cx="68" cy="57" r="5"/><circle cx="99" cy="57" r="5"/></g></g></g></svg>');
}
function drawMenu(){
  const grid=$("menu-grid"), head=$("rail-head"), target=nextTarget();
  grid.replaceChildren();head.replaceChildren();
  const done=new Set(allH().filter(c=>bag.found[c.key]).map(c=>c.era)).size;
  railH(head,"きょうは どこへ いこう？","🚉 "+done+" / 15 えき　　カード "+Object.keys(bag.found).length+" / "+allH().length+"　　なぞ "+Object.keys(bag.quests).length+" / "+questsH.length,done);
  function item(icon,title,sub,fn,cls){
    const b=btnH(grid,"",fn,cls);elH("span",b,"icon",icon);
    const s=elH("span",b);elH("b",s,"",title);elH("small",s,"",sub);
  }
  if(target && target.index>=0 && assignedLevel())item("▶","きょうの かだい",D.eras[target.index].name+"・"+levelMenu(target.level).level_label,()=>openStation(target.index),"today");
  const due=dueH();
  if(due.length)item("↻","おもいだそう",Math.min(3,due.length)+" まいの ふくしゅう",()=>reviewH(due.slice(0,3)),"today");
  item("🚆","たびに でる","すきな テーマで めぐる",routesMenu);
  item("🔍","なぞを とく","ためして たしかめる",mysteries);
  item("🏘️","まちを あるく","えどと いまを くらべる",townH);
  item("🎮","ミニゲーム","つなぐ・さがす・ならべる",gamesH);
  item("🎴","カードずかん","あつめた カードを みる",()=>albumH("all",0));
  item("🚉","じだいの えき","ろせんずから えらぶ",()=>show("line"));
  item("🏅","チャレンジ",target&&target.index>=0?"つぎは "+D.eras[target.index].name+"・"+levelMenu(target.level).level_label:"えきを えらんで クイズ",challengeH,"today");
  const n=Object.values(bag.found);
  $("trip-report").textContent="この端末の探究記録　発見 "+n.length+"枚 ／ 正解経験 "+n.filter(r=>r.skills.length).length+"枚 ／ 24時間以上あけて再正解 "+n.filter(r=>r.wins>=2).length+"枚 ／ ゲーム完走 "+bag.games+"回。探究とゲームは端末保存。メダル・学習時間の連携はチャレンジのみ。";
}
function panelH(title,back){
  show("exp");$("title").textContent=plain(title);
  const root=$("exp-body");root.replaceChildren();
  const bar=elH("div",root,"rowH");
  if(back)btnH(bar,"‹ もどる",back);
  elH("strong",bar,"",title);
  btnH(bar,"🔊 よむ",()=>speakEl([...root.querySelectorAll(".readH")]));
  return root;
}
function sayH(parent,s,auto=true,cls="lead"){
  const p=elH("p",parent,cls+" readH");speakable(p,s);if(auto)autoSpeak([p]);return p;
}
function tileH(parent,title,sub,fn,color){
  const b=btnH(parent,"",fn);elH("b",b,"",title);elH("small",b,"",sub);if(color)b.style.setProperty("--stripe",color);return b;
}
function challengeH(){
  const root=panelH("チャレンジ"), target=nextTarget();
  if(target&&target.index>=0)btnH(root,"▶ "+D.eras[target.index].name+"・"+levelMenu(target.level).level_label,()=>openStation(target.index),"primary");
  sayH(root,"すきな えきを えらぼう。ほかの じだいも まざるよ。",false);
  const list=elH("div",root,"deck");
  D.eras.forEach((e,i)=>tileH(list,e.name,badges(e.id)||"クイズへ",()=>openStation(i),e.color));
}
const routesH=[
 ["🚆","のりもの","edo_nihonbashi meiji_kikansha taisho_tokyoeki showa_shinkansen reiwa_n700s","みちから レールへ。たくさんの ひとが いちどに とおくへ いけるように なったよ。"],
 ["🌾","おこめ","kaizuka inasaku takayuka kenchi komesodo","たべものを とる くらしから、そだてて たくわえる くらしへ。おこめは とちの ゆたかさを はかる めやすにも なったよ。"],
 ["🏯","ぶしと おしろ","bushi yoritomo yoshimitsu nobunaga azuchi_matsumoto ieyasu sankin","ぶしが ちからを もち、ばくふを ひらいたよ。いくさの あと、だいみょうを まとめる きまりも できたよ。"],
 ["🏛️","たてもの","jomon_house yayoi_souko asuka_horyuji nara_shosoin heian_byodoin muromachi_kinkaku taisho_tokyoeki heisei_skytree","すむ、しまう、いのる、あつまる。つかいみちで かたちが どう ちがうかな？"],
 ["📜","ことばと まなび","manyoshu kana genji terakoya internet ai","かく ひと、よむ ひと、はなれた ひとに とどける ほうほう。なにが かわったかな？"],
 ["🌏","うみの むこう","toraijin kenzuishi kentoshi genko teppo edo_dejima kurofune kaika","うみを わたって ひとや ものが いききしたよ。あたらしい ぎじゅつも つたわったよ。"],
 ["🗾","みやこと せいじ","yamatai taika heijokyo heiankyo bakufu edobakufu ishin haihan kenpo","だれが どこで くにを まとめたのかな？ みやこと ばくふの ばしょに ちゅうもくしよう。"],
 ["🎨","うつわと げいじゅつ","jomon_doki yayoidoki kofun_haniwa muromachi_noh suibokuga ukiyoe edo_nami","つかう うつわ、おはかに ならべる はにわ、みて たのしむ え。なにを つたえたいのかな？"]
];
function routeCards(i){return routesH[i][2].split(" ").map(k=>atlas[k]).filter(Boolean)}
function routesMenu(){
  const root=panelH("テーマの たび");
  btnH(root,"🚉 じだいの ろせんず",()=>show("line"));
  const list=elH("div",root,"deck");
  routesH.forEach(([icon,name],i)=>{
    const a=routeCards(i),count=a.filter(c=>bag.routes[i]?.includes(c.key)).length;
    tileH(list,icon+" "+name,(count===a.length?"✓ ":"")+count+" / "+a.length+" かしょ",()=>travelH(i,Math.max(0,a.findIndex(c=>!bag.routes[i]?.includes(c.key)))));
  });
}
function travelH(i,j){
  const a=routeCards(i),c=a[j],route=routesH[i],root=panelH(route[1],routesMenu);
  const seen=bag.routes[i] ||= [];if(!seen.includes(c.key))seen.push(c.key);
  noteH(c);railH(root,eraH(c.era),(j+1)+" / "+a.length+"　"+c.name,positionH(c));
  const row=elH("div",root,"rowH");
  a.forEach((v,k)=>btnH(row,(seen.includes(v.key)?"✓ ":"")+(k+1),()=>travelH(i,k),j===k?"chosen":""));
  if(c.pic)root.append(photoFigure(c.pic,false));
  sayH(root,(j&&a[j-1].era!==c.era?byEra(a[j-1].era).name+"から "+eraH(c.era)+"へ。":"")+(!c.pic?c.name+"。":"")+c.line);
  if(j===a.length-1){
    sayH(root,route[3],false,"reply");
    btnH(root,"この たびで ならべかえ",()=>orderH(a,false,()=>travelH(i,j)),"primary");
    btnH(root,"つぎの たびへ",routesMenu);
  }else btnH(root,"つぎへ ▶ "+a[j+1].name,()=>travelH(i,j+1),"primary");
  const links=elH("div",root,"rowH");
  btnH(links,"この えきへ",()=>openStation(positionH(c)));
  btnH(links,"カードを みる",()=>detailH(c,()=>travelH(i,j)));
  const q=questsH.findIndex(q=>q[0]===c.key);if(q>=0)btnH(links,"🔍 なぞを とく",()=>questH(q));
}

// 選択の結果を見て、手を変えてやり直せる実験。
const questsH=[
 ["takayuka","🌾","おこめを まもれ","じめじめした じめん。おこめを どこに おく？","ゆかを たかくする","かぜが とおり、じめんの しめりけから おこめを まもれるね。","つちの うえに ひろげる","つちの しめりけが おこめに つたわったよ。","あなを ほって いれる","あめが ふると あなに みずが たまったよ。"],
 ["sankin","🏯","だいみょうの たび","くにと えどを いききする だいみょう。たくさんの おともを つれて とおくへ いくと？","やどや ごはんに おかねが かかる","まいにちの やどや しょくじが ひつよう。みちぞいの まちも にぎわったよ。","たびの おかねが いらない","あるいても みんなの ごはんが いるよ。","みちの やどが いらなくなる","いちにちでは つかないよ。よるは どこに とまろう？"],
 ["kenchi","📏","たんぼを しらべよう","むらごとに おさめる おこめを きめたい。なにを しらべる？","たんぼの ひろさと とれだか","とれる おこめの めやすが わかれば、ねんぐを きめる もとに なるよ。","いえの やねの いろ","おなじ いろでも おこめの りょうは ちがったよ。","むらの なまえの ながさ","なまえが みじかい むらにも おおきな たんぼが あったよ。"],
 ["terakoya","🧮","おみせの おてつだい","えどの おみせで ねだんを かいて おつりを わたすよ。なにを ならう？","よみかきと そろばん","ちょうめんに かき、そろばんで おつりを けいさんできたよ。","けんじゅつだけ","つよく なったね。おつりは どうやって だす？","うたの れんしゅうだけ","うたは じょうずに なったね。ねだんを かくには？"],
 ["meiji_kikansha","🚂","にもつを はこべ","せんろで つながる ふたつの まち。おもい にもつを いちどに たくさん はこびたい！","きかんしゃで かしゃを ひく","かしゃを つなげば、たくさんの にもつを まとめて はこべるね。","ひとりで せおう","ひとつで せなかが いっぱい。のこりは どうする？","かごを ひとつ もって あるく","かごに はいりきらないよ。なんども おうふくする ことに！"],
 ["ukiyoe","🎨","おなじ えを くばろう","えどの まちで おなじ えを なんまいも つくるには？","きの いたに ほって する","いたに いろを つけて なんども すれるよ。うきよえの はんがの くふうだね。","いちまいを ちいさく きる","ひとりに えの いちぶしか わたらないよ。","いちまいを まるめる","もちやすく なったけれど、まだ いちまいだよ。"],
 ["shinkansen","🚄","はやい れっしゃの みち","ゆっくり はしる れっしゃが まえに いるよ。どうすれば まえの れっしゃを またずに すすむ？","べつの せんろを つくる","はしる みちを わけると、おそい れっしゃに おいついて まつ ことが へるよ。","おなじ せんろで まつ","まえが あくまで すすめないね。","れっしゃの いろを かえる","いろが かわっても まえには れっしゃが いるね。"],
 ["internet","💻","とおくへ しらせよう","うみの むこうに いる ともだちへ いますぐ しゃしんを おくりたい。","ネットで おくる","しゃしんを データにして、はなれた ひとにも すぐに とどけられるよ。","ふねで てがみを おくる","ふねが つくまで ひにちが かかるよ。","おおごえで よぶ","こえでは しゃしんを みせられないよ。"]
];
function mysteries(){
  const root=panelH("なぞを とく"),grid=elH("div",root,"deck");
  questsH.forEach(([key,icon,title],i)=>tileH(grid,icon+" "+title,(bag.quests[key]?"✓ ":"")+eraH(atlas[key].era),()=>questH(i)));
}
function questH(i){
  const [key,icon,title,prompt,...opts]=questsH[i],c=atlas[key],root=panelH(title,mysteries);
  sayH(root,prompt);
  const scene=elH("div",root,"story");scene.style.cssText="text-align:center;font-size:2rem";scene.textContent=icon;
  const controls=elH("div",root),reply=elH("div",root);reply.setAttribute("aria-live","polite");
  let clean=true;
  for(const k of shuffle([0,2,4])){
    const b=btnH(controls,opts[k],()=>{
      reply.replaceChildren();b.disabled=true;
      scene.textContent=key==="takayuka"?["🌾","🌾💧","🌧️🌾💧"][k/2]:icon+(k?" 💭":" ✨");
      if(key==="takayuka")scene.style.background="linear-gradient(white "+[76,48,25][k/2]+"%,#bddde3 0)";
      if(k){clean=false;sayH(reply,opts[k+1]+" もういちど ためそう。",true,"reply retryH");return}
      controls.replaceChildren();bag.quests[key]=true;noteH(c);
      sayH(reply,opts[1]+" "+eraH(c.era)+"。"+c.line,true,"reply");
      if(c.pic||key==="takayuka")reply.append(photoFigure(c.pic||D.photos.yayoi_souko,false));
      btnH(reply,clean?"★ カードを みる":"☆ カードを みる",()=>detailH(c,()=>questH(i)),"primary");
      btnH(reply,"ほかの なぞへ",mysteries);
    });
    b.style.cssText="display:block;width:100%;margin:7px 0";
  }
}
const placesH=[["🏠","ながや","home meal light"],["🍜","みせ","food shopping clothes"],["🪵","しごとば","work printing"],["📚","てらこや","school"],["🪣","いどば","water fire"],["🌉","にほんばし","horse travel mail"]];
function townH(){
  const root=panelH("えどを あるく");
  sayH(root,"いきたい ばしょを おして、いまと くらべよう。",false);
  const grid=elH("div",root,"deck");grid.id="townH";
  for(const [icon,name,keys] of placesH){
    const list=keys.split(" ");
    const b=btnH(grid,"",()=>townStop(name,list,0));elH("b",b,"",icon);elH("span",b,"",name+" "+list.filter(k=>bag.places[k]).length+"/"+list.length);
  }
  btnH(root,"🔍 えどに なかったものは？",()=>intruderH("edo",townH),"primary");
  btnH(root,"ぜんぶの えを みる",openEdo);
}
function townStop(name,list,i){
  const root=panelH(name,townH),row=elH("div",root,"rowH"),key=list[i],data=cards.find(x=>x.key===key);
  list.forEach((k,j)=>btnH(row,["ひとつめ","ふたつめ","みっつめ"][j],()=>townStop(name,list,j),i===j?"chosen":""));
  const points=[];
  const pair=elH("div",root,"pair");
  ["えど","いま"].forEach((label,j)=>{
    const fig=elH("figure",pair,"side"),img=elH("img",elH("div",fig,"half"));
    img.alt=data.alts[j];setImg(img,D.edo[key]);
    const cap=elH("figcaption",fig,"",label),box=fig.querySelector(".half");
    const pin=elH("span",box,"pinH"),mark=elH("span",box,"markH");
    pin.hidden=mark.hidden=true;
    const [x,y]=data.marks[j];
    mark.style.left=x+"%";mark.style.top=y+"%";
    box.setAttribute("role","button");box.setAttribute("aria-label",label+"の えを しらべる");box.tabIndex=0;
    function point(px,py){
      pin.style.left=px+"%";pin.style.top=py+"%";pin.hidden=false;
      cap.textContent=label+" ✓";
    }
    box.onclick=ev=>{
      const r=box.getBoundingClientRect();
      point((ev.clientX-r.left)*100/r.width,(ev.clientY-r.top)*100/r.height);
    };
    box.onkeydown=ev=>{if(ev.key==="Enter"||ev.key===" "){ev.preventDefault();point(x,y)}};
    points.push(()=>{mark.hidden=false;cap.textContent=data.captions[j]});

  });
  sayH(root,"きになる ところを タッチしよう。なにが かわったかな？ おなじ ところも あるかな？");
  const check=btnH(root,"はっけんを たしかめる",()=>{
    points.forEach(fn=>fn());bag.places[key]=true;keepH();
    elH("small",root,"","🔵 きみの はっけん　🟠 ここにも ちゅうもく");
    check.remove();const p=sayH(root,data.fact,false,"reply");p.innerHTML='<span class="k" data-say="'+esc(data.narration)+'">'+esc(data.fact)+'</span>';autoSpeak([p]);
    btnH(root,"もう ひとつ みる",()=>i+1<list.length?townStop(name,list,i+1):townH(),"primary");
    btnH(root,"くわしく みる",()=>{edoCurrent=data;openEdo()});
  },"primary");
}
function albumH(filter=shelf,page=pageNo){
  shelf=filter;const root=panelH("カードずかん"),row=elH("div",root,"rowH");
  const types={all:"ぜんぶ",found:"はっけん",new:"まだ",person:"ひと",word:"ことば",photo:"しゃしん",era:"じだい"};
  for(const [k,name] of Object.entries(types))btnH(row,name,()=>albumH(k,0),k===filter?"chosen":"");
  const list=allH().filter(c=>filter==="all"||filter===c.kind||(filter==="found"&&bag.found[c.key])||(filter==="new"&&!bag.found[c.key])).sort((a,b)=>positionH(a)-positionH(b));
  const size=8;pageNo=Math.max(0,Math.min(page,Math.ceil(list.length/size)-1));
  elH("small",root,"","☆ はっけん　★ せいかい　👑 べつのひも せいかい");
  const nav=elH("div",root,"rowH");
  btnH(nav,"◀",()=>albumH(filter,pageNo-1)).disabled=!pageNo;
  elH("strong",nav,"",list.length?(pageNo+1)+" / "+Math.ceil(list.length/size)+"（"+list.length+" まい）":"まだ ないよ");
  btnH(nav,"▶",()=>albumH(filter,pageNo+1)).disabled=(pageNo+1)*size>=list.length;
  const grid=elH("div",root,"deck");
  for(const c of list.slice(pageNo*size,pageNo*size+size)){
    const entry=elH("article",grid);
    if(c.pic){const f=photoFigure(c.pic,false);entry.append(f);f.querySelector("img").onclick=()=>detailH(c,()=>albumH())}
    tileH(entry,starsH(c)+" "+c.name,c.kind==="era"?byEra(c.era).start:eraH(c.era),()=>detailH(c,()=>albumH()),byEra(c.era).color);
  }
}
function detailH(c,back){
  noteH(c);const root=panelH("カード",back);
  elH("h2",root,"",starsH(c)+" "+c.name);
  if(c.pic)root.append(photoFigure(c.pic,false));
  sayH(root,eraH(c.era)+"。"+(c.kind==="person"||c.kind==="word"?c.name+"。":"")+c.line);
  btnH(root,"この カードで れんしゅう",()=>reviewH([c],()=>detailH(c,back)),"primary");
  const row=elH("div",root,"rowH");btnH(row,"えきへ",()=>openStation(positionH(c)));
  routesH.forEach((r,i)=>{const j=routeCards(i).indexOf(c);if(j>=0)btnH(row,r[0]+" "+r[1],()=>travelH(i,j))});
  const q=questsH.findIndex(x=>x[0]===c.key);if(q>=0)btnH(row,"なぞを とく",()=>questH(q));
}

// ミニゲーム。訂正後の正解で最初の結果を上書きしない。
const kindH=k=>allH().filter(c=>c.kind===k);
function gamesH(){
  const root=panelH("ミニゲーム"),grid=elH("div",root,"deck");
  const modes=[
    ["🚃 じだいの れんけつ","ふるい えきから つなごう",()=>orderH(kindH("era"),false,gamesH)],
    ["🖼️ しゃしんの たび","じだいの じゅんに ならべよう",()=>orderH(kindH("photo"),false,gamesH)],
    ["👀 どっちが むかし？","ふたつの しゃしんを くらべよう",()=>orderH(kindH("photo"),true,gamesH)],
    ["🕵️ タイムパトロール","みらいの ものを さがそう",()=>intruderH(null,gamesH)],
    ["🤝 だれの しごと？","ひとと したことを むすぼう",()=>pairsH("person")],
    ["🚉 まいごの ひと","ぴったりの えきに おくろう",()=>pairsH("station")],
    ["🧩 ことばあわせ","いみと ことばを むすぼう",()=>pairsH("word")],
    ["🔁 おもいだそう","ふくしゅうと あたらしい 3まい",()=>reviewH(practiceH(),gamesH)],
    ["🏠 むかしと いま","おなじ やくめを むすぼう",()=>pairsH("life")]
  ];
  for(const args of modes)tileH(grid,...args);
}
function practiceH(){
  const list=shuffle(allH());
  return [...new Set([...dueH(),...list.filter(c=>bag.found[c.key]?.last===false),...list.filter(c=>!bag.found[c.key]),...list])].slice(0,3);
}
function finishH(root,again,back,correct,total){
  bag.games++;keepH();
  elH("h3",root,"","🎫 ゴール！ はじめに できたのは "+correct+" / "+total);
  const row=elH("div",root,"rowH");btnH(row,"もういちど",again);btnH(row,"ほかへ",back);btnH(row,"ずかん",()=>albumH("found",0));
}
function differentH(pool,n){
  const m=new Map();for(const c of shuffle(pool))if(!m.has(c.era))m.set(c.era,c);
  return [...m.values()].slice(0,n);
}
function orderH(pool,two,back){
  const root=panelH(two?"どっちが むかし？":"れんけつ",back);
  const a=differentH(pool,two?2:3).sort((a,b)=>positionH(a)-positionH(b));
  sayH(root,two?"ふるい じだいの ほうを おそう。":"カードの じだいが ふるい じゅんに おして、れっしゃを つなごう。");
  const track=elH("div",root,"trackH","🚂"),grid=elH("div",root,"deck"),fb=elH("div",root);
  let step=0,errors=0,missed=false;
  for(const c of shuffle(a)){
    const entry=elH("article",grid);
    const b=btnH(entry,c.pic?"えらぶ":c.name,()=>{
      fb.replaceChildren();
      if(c!==a[step]){
        if(!missed){errors++;missed=true;noteH(a[step],false,"order")}
        sayH(fb,eraH(c.era)+"。もっと まえの カードが あるよ。",true,"reply retryH");return;
      }
      if(!missed && step<a.length-1)noteH(c,true,"order");else noteH(c);
      b.disabled=true;elH("span",track,"onH",byEra(c.era).name);
      missed=false;step++;
      if(two||step===a.length){
        grid.remove();if(two)elH("span",track,"onH",byEra(a[1].era).name);
        sayH(fb,a.map(x=>eraH(x.era)+(x.kind==="era"?"":"の "+x.name)).join("、つぎは ")+"。",true,"reply");
        finishH(root,()=>orderH(pool,two,back),back,step-errors,step);
      }else sayH(fb,eraH(c.era)+"。つぎは？",true,"reply");
    });
    if(c.pic){const fig=photoFigure(c.pic,false);entry.prepend(fig);fig.querySelector("img").onclick=()=>b.click();b.setAttribute("aria-label",plain(c.name))}
  }
}
function intruderH(fixed,back){
  const choices=["jomon","yayoi","kofun","nara","heian","kamakura","muromachi","azuchi","edo","meiji"];
  const era=fixed||shuffle(choices)[0],root=panelH("タイムパトロール",back);
  const photos=kindH("photo"),a=shuffle(photos.filter(c=>c.era===era)).slice(0,2);
  const future=shuffle(photos.filter(c=>positionH(c)>eraIds().indexOf(era)&&positionH(c)>=10))[0];
  sayH(root,eraH(era)+"に タイムスリップ！ この ころ まだ なかったものは どれ？");
  const grid=elH("div",root,"deck"),fb=elH("div",root);let clean=true;
  for(const c of shuffle([...a,future])){
    const entry=elH("article",grid),fig=photoFigure(c.pic,false);entry.append(fig);
    const b=btnH(entry,c.name,()=>{
      fb.replaceChildren();
      if(c!==future){
        if(clean)noteH(future,false,"future");clean=false;b.disabled=true;
        sayH(fb,c.line+" この じだいの なかまだよ。",true,"reply retryH");return;
      }
      if(clean)noteH(c,true,"future");grid.remove();
      sayH(fb,eraH(c.era)+"から きたよ。"+c.line,true,"reply");
      finishH(root,()=>intruderH(fixed,back),back,+clean,1);
    });
    fig.querySelector("img").onclick=()=>b.click();
  }
}
const lifeH=[["あんどん","でんとう","あかり"],["ひきゃく","メール","しらせを とどける"],["てらこや","がっこう","まなぶ"],["いど","すいどう","みずを える"],["かごで いどう","タクシー","ひとを はこぶ"],["かまど","ガスコンロ","りょうり"]];
function pairsH(mode){
  const root=panelH(mode==="life"?"むかしと いま":"ペアを つくろう",gamesH);
  const a=mode==="life"?shuffle(lifeH).slice(0,3).map(([name,line,hint])=>({name,line,hint})):
    mode==="station"?differentH(kindH("person"),3):shuffle(kindH(mode)).slice(0,3);
  sayH(root,mode==="life"?"むかしと いま。おなじ やくめの ペアを つくろう。":mode==="station"?"ひとを えらんで、かつやくした じだいに おくろう。":"なまえと せつめいを ひとつずつ おそう。");
  const grid=elH("div",root,"deck"),left=elH("div",grid),right=elH("div",grid),fb=elH("div",root);
  let picked=[null,null],done=0;const missed=new Set();
  for(const side of [0,1])for(const c of shuffle(a)){
    const label=side?(mode==="station"?eraH(c.era):c.line):c.name;
    const b=btnH(side?right:left,"",()=>{
      picked[side]?.b.classList.remove("chosen");picked[side]={b,c};b.classList.add("chosen");
      fb.replaceChildren();if(!picked.every(Boolean)){autoSpeak([b]);return}
      const [x,y]=picked;picked=[null,null];x.b.classList.remove("chosen");y.b.classList.remove("chosen");
      if(x.c!==y.c){
        if(!missed.has(x.c)&&x.c.key)noteH(x.c,false,mode);
        missed.add(x.c);sayH(fb,"もういちど。ヒントは "+(x.c.hint|| (mode==="station"?x.c.line:eraH(x.c.era))),true,"reply retryH");return;
      }
      if(!missed.has(c)&&c.key)noteH(c,true,mode);
      x.b.disabled=y.b.disabled=true;x.b.classList.add("chosen");y.b.classList.add("chosen");
      sayH(fb,c.name+"。"+(c.hint||eraH(c.era)+"。"+c.line),true,"reply");
      if(++done===3)finishH(root,()=>pairsH(mode),gamesH,3-missed.size,3);
    });
    b.style.cssText="display:block;width:100%;margin-bottom:8px;font-size:.91rem";speakable(b,label);
  }
}
function reviewH(list,back=()=>show("menu"),i=0,errors=[]){
  const c=list[i],root=panelH("おもいだそう "+(i+1)+" / "+list.length,back);
  const id=c.kind==="era"?"history.eras.desc."+c.era:"history."+c.kind+"."+c.key;
  const q=makeQuestion(id);
  if(c.pic)root.append(photoFigure(c.pic,false));
  sayH(root,q.prompt);
  const grid=elH("div",root,"deck");
  for(const opt of q.options)btnH(grid,q.label(opt),()=>{
    grid.remove();const ok=opt===q.correct;noteH(c,ok,"recall");if(!ok)errors.push(c);
    sayH(root,(ok?"せいかい！ ":"こたえは ")+q.label(q.correct)+"。"+q.explain,true,ok?"reply":"reply retryH");
    if(i+1<list.length)btnH(root,"つぎへ ▶",()=>reviewH(list,back,i+1,errors),"primary");
    else finishH(root,()=>reviewH(errors.length?errors:list,back),back,list.length-errors.length,list.length);
  });
}
function cardForH(id){
  const a=id.split(".");
  return a[1]==="eras"?a[2]==="desc"?atlas["era_"+a[3]]:null:["photo","person","word"].includes(a[1])?atlas[a[2]]:null;
}

// ---------- 路線図と駅 ----------

function drawLine(){

  $("lengths").replaceChildren(...D.eras.map(e=>{ const s=document.createElement("span"); s.style.flex=String(e.years); s.style.background=e.color; s.title=plain(e.name); return s; }));
  $("len-left").innerHTML = ruby("{縄文|じょうもん}は とても {長|なが}い");
  $("len-right").innerHTML = ruby("{令和|れいわ}は はじまったばかり");
  $("line-note").innerHTML = ruby("{上|うえ}の {帯|おび}は、{時代|じだい}の {長|なが}さくらべ。{駅|えき}を おすと、その{時代|じだい}の くらしが {見|み}られるよ。");
  $("line").replaceChildren(...D.eras.map((e,i)=>{
    const li = document.createElement("li"), b = document.createElement("button"); b.type = "button";
    b.innerHTML = `<span class="dot" style="border-color:${e.color}"></span><span><span class="st-name">${ruby(e.name)}</span><br><span class="st-start">${ruby(e.start)}</span></span><span class="badges">${esc((bag.found["era_"+e.id]?"☆ ":"")+badges(e.id))}</span>`;
    b.onclick = () => { wake(); openStation(i); };
    li.append(b); return li;
  }));

}
function openStation(i){
  station = i; const e = D.eras[i];
  show("station");
  $("sign").style.borderColor = e.color;
  $("sign-start").innerHTML = ruby(e.start);
  $("sign-name").innerHTML = ruby(e.name);
  $("sign-reading").textContent = e.reading + " じだい";
  speakable($("station-line"), e.line);
  $("station-photos").replaceChildren(...Object.values(D.photos).filter(p=>p.era===e.id).map(p=>photoFigure(p)));
  $("station-people").replaceChildren(...D.people.filter(p=>p.era===e.id).map(p=>{
    const d = document.createElement("div"); d.className = "person";
    d.innerHTML = `<span class="badge" style="background:${e.color}">${esc(plain(p.name)[0])}</span><div><b>${ruby(p.name)}</b><p></p></div>`;
    speakable(d.querySelector("p"), p.line); return d;
  }));
  const words = D.words.filter(w=>w.era===e.id);
  $("words-head").hidden = !words.length;
  $("station-words").replaceChildren(...words.map(w=>{
    const d = document.createElement("div"); d.className = "word";
    d.innerHTML = `<b>${ruby(w.name)}</b><p></p>`; speakable(d.querySelector("p"), w.line); return d;
  }));
  $("station-extra").replaceChildren();
  if (e.id === "edo") { const b = document.createElement("button"); b.type = "button"; b.innerHTML = ruby("🏮 {江戸|えど}と いまを {見|み}くらべる"); b.onclick = () => { wake(); openEdo(); }; $("station-extra").append(b); }
  drawLevels();
  const links=$("station-trip");links.replaceChildren();
  noteH(atlas["era_"+e.id]);
  routesH.forEach((r,i)=>{const j=routeCards(i).findIndex(c=>c.era===e.id);if(j>=0)btnH(links,r[0]+" "+r[1],()=>travelH(i,j))});
  if(e.id==="edo")btnH(links,"まちを あるく",townH);
  const past=cmQuizResults(), misses=baseIds(e.id).filter(id=>past[id]?.last===false).map(cardForH).filter(Boolean);
  if(misses.length)btnH(links,"↻ まちがえた カード",()=>reviewH(misses.slice(0,3),()=>openStation(station)));
  const prev = D.eras[i-1], next = D.eras[i+1];
  $("go-prev").innerHTML = prev ? "◀ " + ruby(prev.name) : ""; $("go-prev").disabled = !prev; $("go-prev").style.visibility = prev ? "" : "hidden";
  $("go-next").innerHTML = next ? ruby(next.name) + " ▶" : ""; $("go-next").disabled = !next; $("go-next").style.visibility = next ? "" : "hidden";
  diagnostic("station",{era:e.id});
  readStation(true);
  resize();
}
function readStation(auto=false){
  const e = D.eras[station];
  const intro = document.createElement("span"); speakable(intro, `{${plain(e.name)}|${e.reading}}{時代|じだい}。`);
  intro.hidden = true; $("station-line").prepend(intro);
  const els = [$("station-line"), ...$("station-photos").querySelectorAll("figcaption > span"), ...$("station-people").querySelectorAll("p"), ...$("station-words").querySelectorAll("p")];
  (auto ? autoSpeak : speakEl)(els, ()=>intro.remove());
}
$("station-read").onclick = () => { wake(); readStation(false); };
$("go-prev").onclick = () => { wake(); if (station>0) openStation(station-1); };
$("go-next").onclick = () => { wake(); if (station<D.eras.length-1) openStation(station+1); };
$("go-line").onclick = () => { wake(); show("line"); };

// ---------- 級のボタン・問題えらび・カード ----------
function drawLevels(){
  const e = D.eras[station];
  $("station-msg").textContent = "";
  $("cold-label").hidden=!levelExists(e.id,2);
  $("station-levels").replaceChildren(...[1,2,3].filter(l=>levelExists(e.id,l)).map(level=>{
    const m = levelMenu(level), open = levelOpen(e.id, level), done = exploreDone(e.id, level);
    const b = document.createElement("button"); b.type = "button"; b.className = (level===1 ? "primary" : "") + (done ? " done" : "");
    b.innerHTML = ruby(`${open ? "" : "🔒 "}${m.level_label}（${m.count}{問|もん}）${done ? " "+levelMark(e.id,level) : ""}`);
    b.onclick = () => {
      wake();
      if (!open) { $("station-msg").innerHTML = ruby(`${levelMenu(level-1).level_label}を おわると、${m.level_label}が ひらくよ。`); resize(); return; }
      startExplore(station, level);
    };
    return b;
  }));
  resize();
}
function baseIds(era){
  const ids = eraIds(), i = ids.indexOf(era), out = ["history.eras.desc."+era];
  if (i+1 < ids.length) out.push("history.eras.next."+era);
  if (i > 0) out.push("history.eras.prev."+era);
  out.push(...Object.values(D.photos).filter(p=>p.era===era).map(p=>"history.photo."+p.key));
  out.push(...D.people.filter(p=>p.era===era).map(p=>"history.person."+p.id));
  return out.concat(D.words.filter(w=>w.era===era).map(w=>"history.word."+w.id));
}
function bookLevelParts(era, level){
  let parts = bookParts().filter(p=>p.item.era===era);
  if (level===2) { const star = parts.filter(p=>p.item.star); if (star.length>=3) parts = star; }
  return level>=2 && parts.length>=3 ? parts : [];
}
function pickExplore(era, level){
  // まず 初級の問題（ふり返り）、そのあと 本の問題。どちらも、やっていない問題・前にまちがえた問題を先に出す。
  const results = cmQuizResults(), m = levelMenu(level);
  const parts = bookLevelParts(era, level), nBook = Math.min(m.book_count, parts.length);
  const book = cmPriorityFirst(shuffle(parts), p=>[p.id], results).slice(0, nBook);
  // 同じ文の空らんは つづけて出す（カードも1枚にまとまる）。
  book.sort((a,b)=>a.item.no-b.item.no || a.index-b.index);
  const base = cmPriorityFirst(shuffle(baseIds(era)), q=>[q], results).slice(0, m.count-nBook);
  // 比較問題は最大2問。選んだ駅の資料も候補に残す。
  const near=eraIds().filter(e=>e!==era && Math.abs(eraIds().indexOf(e)-eraIds().indexOf(era))<=2);
  const pool=near.flatMap(baseIds);
  let limit=Math.min(2,base.length-1);
  for(const [i,id] of base.entries()){
    const prefix=["history.photo.","history.eras.desc."].find(p=>id.startsWith(p));
    if(!prefix || limit<=0 || Math.random()>=0.55 || results[id]?.last===false)continue;
    const choices=pool.filter(q=>q.startsWith(prefix)&&!base.includes(q));
    if(choices.length){base[i]=cmPriorityFirst(choices,q=>[q],results)[0];limit--}
  }
  return [...base, ...book.map(p=>p.id)];
}
let waitingExplore = null, study = null;
function startExplore(index, level){
  const e = D.eras[index], m = levelMenu(level);
  if (level >= 2 && !args.book) {
    waitingExplore = {index, level};
    $("station-msg").textContent = "本の問題を読みこんでいます…";
    if (!bookRequested && send("book")) bookRequested = true;
    resize(); return;
  }
  const ids = pickExplore(e.id, level);
  if (ids.length !== m.count) { $("station-msg").textContent = "問題を用意できませんでした。"; diagnostic("quiz_error",{qid:m.id}); return; }
  const bookIds = ids.filter(id=>id.startsWith("history.book."));
  if (!bookIds.length) { startQuiz(m.id, null, {era:e.id, ids}); return; }
  if($("cold").checked){startQuiz(m.id,null,{era:e.id,ids,cold:true});return}
  study = {menu:m.id, era:e.id, ids};
  $("station-msg").textContent = "";
  show("study");
  $("study-title").innerHTML = ruby(`${e.name}{時代|じだい}（${m.level_label}）`);
  const seen = new Set(), cards = [];
  for (const id of bookIds) {
    const part = bookPartById(id), key = part.q ? id : part.item.id + (part.item.stem2 && part.index >= part.item.stem2_at ? ":2" : "");
    if (seen.has(key)) continue; seen.add(key);
    const d = document.createElement("div"); d.className = "word";
    d.innerHTML = `<p></p><span class="src"></span>`;
    speakable(d.querySelector("p"), bookCardText(part, bookIds));
    d.querySelector(".src").textContent = `${part.item.id}${part.item.star ? " ★" : ""}`;
    cards.push(d);
  }
  $("study-cards").replaceChildren(...cards);
  diagnostic("study",{menu:m.id, era:e.id, cards:cards.length});
  autoSpeak([...$("study-cards").querySelectorAll("p")]);
  resize();
}
$("study-read").onclick = () => { wake(); speakEl([...$("study-cards").querySelectorAll("p")]); };
$("study-start").onclick = () => { wake(); if (study) { const s = study; study = null; startQuiz(s.menu, null, {era:s.era, ids:s.ids}); } };
// 本の文に 答えを入れた「カード」の文。marked の問題の答えは【　】で かこむ。
function blankKey(part){ return part.label.replace(/^[①-⑨](?=[A-F])/,""); }
function bookCardText(part, marked=[]){
  const item = part.item, mark = p => marked.includes(p.id) ? `【${p.answer_r || p.answer}】` : (p.answer_r || p.answer);
  if (part.q) return `${part.q.replace(/^（[A-F]）…/,"")} → ${mark(part)}`;
  const second = item.stem2 && part.index >= item.stem2_at, stem = second ? item.stem2 : (item.stem || item.stem2 || "");
  const fills = item.parts.filter((p,i)=>!p.q && (!item.stem2 || (i >= item.stem2_at) === !!second));
  return stem.replace(/（([①-⑨A-F]?|　)）/g,(all,label)=>{
    const lab = label === "　" ? "" : label, p = fills.find(x=>blankKey(x)===lab);
    return p ? mark(p) : all;
  });
}

// ---------- 問題づくり ----------
function shuffle(a){ a=[...a]; for (let i=a.length-1;i>0;i--){ const j=Math.floor(Math.random()*(i+1)); [a[i],a[j]]=[a[j],a[i]]; } return a; }
const eraIds = () => D.eras.map(e=>e.id);
function nearEras(correct, avoid=[]){
  const ids = eraIds(), i = ids.indexOf(correct);
  const pool = ids.filter((id,j)=>id!==correct && !avoid.includes(id) && Math.abs(j-i)<=3);
  return shuffle(pool).slice(0,2);
}
function eraLabel(id){ return D.eras.find(e=>e.id===id).name; }
function personById(id){ return D.people.find(p=>p.id===id); }
function makeQuestion(id){
  // 問題IDから、問題文・選択肢・正解を作る（記録の検証は Python 側で正解を作りなおす）。
  let m;
  if ((m = id.match(/^history\.eras\.(next|prev|desc)\.([a-z]+)$/))) {
    const [ , kind, era] = m, ids = eraIds(), i = ids.indexOf(era);
    const correct = kind==="next" ? ids[i+1] : kind==="prev" ? ids[i-1] : era;
    const opts = shuffle([correct, ...nearEras(correct, [era])]);
    const e = D.eras[i];
    const prompt = kind==="desc" ? `「${e.line}」 どの{時代|じだい}の {駅|えき}？`
      : kind==="next" ? `${e.name}{駅|えき}を {出|で}ました。つぎは、どの{駅|えき}？`
      : `${e.name}{駅|えき}に {着|つ}きました。ひとつ まえの{駅|えき}は？`;
    return {id, kind:"era", prompt, announce: kind==="next" ? "つぎは" : kind==="prev" ? "まえは" : "ヒント",
            options:opts, correct, label:eraLabel, say:x=>D.eras.find(e=>e.id===x).reading,
            explain:`${eraLabel(correct)}{時代|じだい}。${D.eras.find(x=>x.id===correct).line}`};
  }
  if ((m = id.match(/^history\.photo\.([a-z0-9_]+)$/))) {
    const p = D.photos[m[1]], opts = shuffle([p.era, ...nearEras(p.era)]);
    return {id, kind:"era", prompt:"この{写真|しゃしん}の なかみと ゆかりの ある {時代|じだい}は？", photo:p, options:opts, correct:p.era,
            label:eraLabel, say:x=>D.eras.find(e=>e.id===x).reading, explain:p.caption};
  }
  if ((m = id.match(/^history\.person\.([a-z]+)$/))) {
    const p = personById(m[1]);
    const others = shuffle(D.people.filter(x=>x.id!==p.id)).slice(0,2).map(x=>x.id);
    return {id, kind:"person", prompt:`「${p.line}」 これは だれ？`, options:shuffle([p.id,...others]), correct:p.id,
            label:x=>personById(x).name, say:x=>personById(x).reading,
            explain:`${p.name}。${eraLabel(p.era)}{時代|じだい}の {人|ひと}です。`};
  }
  if ((m = id.match(/^history\.word\.([a-z0-9]+)$/))) {
    const w = D.words.find(x=>x.id===m[1]);
    if (!w) return null;
    // まちがいの選択肢は、同じ時代のカード（いっしょに習ったことば）から。
    const same = shuffle(D.words.filter(x=>x.era===w.era && x.id!==w.id)), other = shuffle(D.words.filter(x=>x.era!==w.era));
    const opts = shuffle([w.id, ...[...same, ...other].slice(0,2).map(x=>x.id)]);
    const byId = x => D.words.find(y=>y.id===x);
    return {id, kind:"word", prompt:`「${w.line}」 これは なに？`, options:opts, correct:w.id,
            label:x=>byId(x).name, say:x=>byId(x).reading, explain:`${w.name}。${eraLabel(w.era)}{時代|じだい}の ことばです。`};
  }
  const part = bookPartById(id);
  if (part) return bookQuestion(part, quiz?.ids || []);
  return null;
}
// 出題の優先（2026-12-17、ちょこまな共通）：
// ①やったことない問題（答えた記録がない）と前回まちがえた問題を先に（その中はランダム）。
// ②次に、正解したことはあるが正解率が低い問題（80%未満）を正解率の低い順に。③その次に、しばらく出ていない問題（最後に答えた日が古い順）。
function cmQuizResults(){return load("quiz-results") || {}}
function cmPriorityKey(id, results){
  const r = results[id];
  if (!r || typeof r !== "object" || r.last === false) return [0, Math.random()];
  if (r.n && r.c / r.n < 0.8) return [1, r.c / r.n];
  return [2, r.t || 0];
}
// ids(x) が返す問題のうち、いちばん優先の高いものでならべる。
function cmPriorityFirst(list, ids, results){
  const best = x => ids(x).map(id => cmPriorityKey(id, results)).sort((a,b)=>a[0]-b[0]||a[1]-b[1])[0];
  return list.map(x => [best(x), x]).sort((a,b)=>a[0][0]-b[0][0]||a[0][1]-b[0][1]).map(p => p[1]);
}
function cmRecordResult(id, ok){
  const results = cmQuizResults(), old = (results[id] && typeof results[id] === "object") ? results[id] : {n:0, c:0};
  results[id] = {n:old.n + 1, c:old.c + (ok ? 1 : 0), last:ok, t:Date.now()};
  save("quiz-results", results);
}
function pickQuiz(menu){
  const results = cmQuizResults();
  if (menu === "history.eras.station") {
    const ids = eraIds();
    const pool = cmPriorityFirst(shuffle([...ids.slice(0,-1).map(e=>"history.eras.next."+e), ...ids.slice(1).map(e=>"history.eras.prev."+e), ...ids.map(e=>"history.eras.desc."+e)]), q=>[q], results);
    const out = [], used = new Set();
    for (const q of pool) { const era = q.split(".").at(-1); if (used.has(era)) continue; used.add(era); out.push(q); if (out.length===D.quiz_count) break; }
    return out;
  }
  if (menu === "history.photos.era") {
    const byEra = {}; for (const p of Object.values(D.photos)) (byEra[p.era] ||= []).push("history.photo."+p.key);
    return cmPriorityFirst(shuffle(Object.keys(byEra)), e=>byEra[e], results).slice(0,D.quiz_count)
      .map(e=>cmPriorityFirst(shuffle(byEra[e]), q=>[q], results)[0]);
  }
  if (menu === "history.people.who") return cmPriorityFirst(shuffle(D.people.map(p=>"history.person."+p.id)), q=>[q], results).slice(0,D.quiz_count);
  const meta = D.menus[menu];
  const parts = bookPool(meta.section, meta.star_only);
  const byItem = {}; for (const p of parts) (byItem[p.item.id] ||= []).push(p);
  return cmPriorityFirst(shuffle(Object.values(byItem)), list=>list.map(p=>p.id), results).slice(0,D.quiz_count)
    .map(list=>cmPriorityFirst(shuffle(list), p=>[p.id], results)[0].id);
}

// ---------- 本の問題 ----------
function bookParts(){
  if (!args?.book) return [];
  if (bookParts.cache?.src === args.book) return bookParts.cache.list;
  const list = [];
  for (const item of args.book) item.parts.forEach((part,index)=>list.push({...part, item, index}));
  bookParts.cache = {src:args.book, list}; return list;
}
function bookPartById(id){ return bookParts().find(p=>p.id===id); }
function bookPool(section, starOnly){ return bookParts().filter(p=>p.item.section===section && (!starOnly || p.item.star)); }
const isPersonQ = p => /だれ|人物|人を|人々/.test(plain(p.q || p.item.stem || ""));
function bookQuestion(part, round=[]){
  // まちがいの選択肢は、同じ時代・同じ種類（人物かどうか）・近い長さの答えから選ぶ。
  const ids = eraIds(), era = ids.indexOf(part.item.era), len = part.answer.length, person = isPersonQ(part);
  // この回のカードで読んだことば（round）を、いちばん先に使う。
  const score = p => Math.abs(ids.indexOf(p.item.era)-era)*2 + (p.item.section===part.item.section?0:2) + (round.includes(p.id)?-3:0)
    + (isPersonQ(p)===person?0:4) + Math.abs(p.answer.length-len)*.4 + Math.random();
  const seen = new Set([part.answer]), picks = [];
  for (const p of bookParts().filter(p=>p.answer!==part.answer).map(p=>[score(p),p]).sort((x,y)=>x[0]-y[0]).slice(0,10).sort(()=>Math.random()-.5)) {
    if (seen.has(p[1].answer)) continue; seen.add(p[1].answer); picks.push(p[1].answer); if (picks.length===2) break;
  }
  return {id:part.id, kind:"book", part, options:shuffle([part.answer,...picks]), correct:part.answer,
          label:x=>bookParts().find(p=>p.answer===x)?.answer_r || x, say:x=>spoken(bookParts().find(p=>p.answer===x)?.answer_r || x).replace(/（[^）]*）/g,""), explain:""};
}
function blankHtml(text, current){
  // 本文の（①）や（A）を空らんにする。いま答える空らんだけ目立たせる。
  return ruby(text).replace(/（([①-⑨A-F]?|　)）/g,(all,label)=>{
    const lab = label === "　" ? "" : label;
    return `<span class="blank${lab===current || (lab==="" && current==="") ? "" : " other"}">${lab || "？"}</span>`;
  });
}
function drawBookContext(q){
  const box = $("book-context"); box.replaceChildren();
  if (q.kind !== "book") return;
  const {part} = q, item = part.item;
  const head = document.createElement("p"); head.className = "note";
  head.textContent = `${item.section}　${item.id}${item.star?" ★":""}（${item.page}ページ）`;
  box.append(head);
  if (item.source) { const s = document.createElement("div"); s.className = "source-box"; speakable(s, item.source, "<b>史料</b> "); box.append(s); }
  const stem = part.q ? (item.stem2 && part.index >= item.stem2_at ? item.stem2 : item.stem) : item.stem;
  if (stem) { const p = document.createElement("p"); p.className = "lead"; p.innerHTML = blankHtml(stem, part.q ? "\u0000" : part.label.replace(/^[①-⑨](?=[A-F])/,"")); box.append(p); }
  // 「①の人物の…」のように前の小問を使う問題では、前の小問と答えを見せる。
  if (part.q) for (const ref of new Set(part.q.match(/[①-⑨](?=の|で|が|は|を|に|と)/g) || [])) {
    const prev = item.parts.find((p,i)=>i < part.index && p.label === ref);
    if (prev) { const r = document.createElement("p"); r.className = "figure-note"; r.innerHTML = ruby(`${ref} ${prev.q || ""} → ${prev.answer_r || prev.answer}`); box.append(r); }
  }
  if (item.figure) { const f = document.createElement("p"); f.className = "figure-note"; f.innerHTML = ruby("図・写真（本では絵や写真）："+item.figure); box.append(f); }
}

// ---------- クイズ ----------
function startQuiz(menu, single=null, round=null){
  const ids = single ? [single] : round.ids;
  if (!ids.length) return;
  quiz = {menu, lookup:!!single, ids, index:0, results:[], attempt: single ? null : {
    id:uuid(), menu, era:round.era, cold:!!round.cold, content_version:D.version, started:time(), ended:null, status:"active", questions:[], intervals:[],
    voice:settings.voice, rate:settings.rate, assignment:args.assignment?.menu_id===menu ? args.assignment.plan_item_id : null}};
  show("quiz"); $("lookup-banner").hidden = !single;
  diagnostic("quiz_start",{menu, lookup:!!single});
  showQuestion();
}
function showQuestion(){
  const q = makeQuestion(quiz.ids[quiz.index]);
  if (!q) { diagnostic("quiz_error",{qid:quiz.ids[quiz.index]}); show("menu"); return; }
  quiz.q = q; quiz.answered = false; quiz.heardFull = false; quiz.shownAt = performance.now();
  if (quiz.attempt) quiz.attempt.questions.push({id:q.id, options:q.options, shown:time()});
  $("quiz-progress").textContent = quiz.lookup ? "確認" : `${quiz.index+1} / ${quiz.ids.length}`;
  $("pips").replaceChildren(...quiz.ids.map((_,i)=>{ const p=document.createElement("i"); p.className = quiz.results[i]===true?"ok":quiz.results[i]===false?"ng":i===quiz.index?"now":""; return p; }));
  drawBookContext(q);
  const announce = q.announce ? `<span class="announce">${esc(q.announce)}</span>` : "";
  if (q.kind === "book") speakable($("prompt"), q.part.q ? q.part.q : (q.part.label ? `（${q.part.label}）に あてはまる ことばは？` : "（　）に あてはまる ことばは？"));
  else speakable($("prompt"), q.prompt, announce);
  $("quiz-photo").hidden = !q.photo;
  if (q.photo) { setImg($("quiz-photo").querySelector("img"), q.photo); const c=$("quiz-photo").querySelector(".credit"); c.textContent=`${q.photo.credit||"Wikimedia Commons"}（${q.photo.license}）`; }
  $("choices").className = "choices" + (q.kind==="book" && q.options.some(o=>o.length>9) ? " wide" : "");
  $("choices").replaceChildren(...q.options.map(opt=>{
    const li = document.createElement("li"), b = document.createElement("button"); b.type = "button"; b.dataset.opt = opt;
    b.innerHTML = ruby(q.label(opt)); b.onclick = () => answer(opt,"choice"); li.append(b); return li;
  }));
  $("feedback").hidden = true; $("next").hidden = true; $("voice-confirm").hidden = true;
  $("voice-row").hidden = false; $("voice-status").textContent = Recognition ? "" : "このブラウザーでは声の回答を使えません。";
  $("mic").disabled = !Recognition;
  const readEls = [...$("book-context").querySelectorAll(".source-box,.lead"), $("prompt")];
  autoSpeak(readEls, full=>{ quiz && (quiz.heardFull = full); });
  resize();
}
$("quiz-read").onclick = () => { wake(); speakEl([...$("book-context").querySelectorAll(".source-box,.lead"), $("prompt")], full=>{ if (quiz) quiz.heardFull = quiz.heardFull || full; }); };
function answer(opt, method){
  if (!quiz || quiz.answered || !quiz.q.options.includes(opt)) return;
  wake(); stopListening(); stopSpeech();
  const q = quiz.q, right = opt === q.correct;
  quiz.answered = true; quiz.results[quiz.index] = right;
  if (!quiz.lookup) {
    cmRecordResult(q.id,right);
    const c=cardForH(q.id);if(c)noteH(c,right,"challenge");
  }
  if (quiz.attempt) Object.assign(quiz.attempt.questions.at(-1), {choice:opt, answered:time(), input_method:method, heard_full:!!quiz.heardFull});
  diagnostic("answer",{qid:q.id, correct:right, method, ms:Math.round(performance.now()-quiz.shownAt)});
  for (const b of $("choices").querySelectorAll("button")) {
    b.disabled = true;
    if (b.dataset.opt === q.correct) b.classList.add("correct"); else if (b.dataset.opt === opt) b.classList.add("wrong");
  }
  $("voice-row").hidden = true; $("voice-confirm").hidden = true;
  const fb = $("feedback"); fb.hidden = false; fb.className = right ? "ok" : "ng";
  const head = right ? "せいかい！" : `ざんねん。こたえは ${plain(q.label(q.correct))}。`;
  let body = q.explain;
  if (q.kind === "book") {
    const item = q.part.item, notes = [...(item.notes||[])];
    fb.innerHTML = `<strong></strong> <span class="ex"></span><p class="card"></p>`;
    speakable(fb.querySelector(".card"), bookCardText(q.part, [q.part.id]));
    const refs = document.createElement("div"); refs.className = "refs";
    refs.innerHTML = notes.map(n=>`<div>※${ruby(n)}</div>`).join("") + (item.refs||[]).map(r=>`<div><b>参考：${ruby(r.title)}</b> ${ruby(r.body)}</div>`).join("");
    fb.append(refs);
  } else fb.innerHTML = `<strong></strong> <span class="ex"></span>`;
  speakable(fb.querySelector("strong"), head);
  speakable(fb.querySelector(".ex"), q.kind==="book" ? "" : body);
  if (q.kind==="book" && right) fb.querySelector(".ex").textContent = "";
  const last = quiz.index === quiz.ids.length-1;
  $("next").hidden = false; $("next").textContent = quiz.lookup ? "メニューへ" : last ? "けっかを 見る" : "つぎの もんだい ▶";
  speakEl([fb.querySelector("strong"), fb.querySelector(".ex"), ...(right ? [] : fb.querySelectorAll(".card"))]);
  $("next").focus({preventScroll:true});
  resize();
}
$("next").onclick = () => {
  wake();
  if (!quiz) return show("menu");
  if (quiz.lookup) { quiz = null; return show("menu"); }
  if (quiz.index < quiz.ids.length-1) { quiz.index++; showQuestion(); return; }
  finishQuiz();
};
function finishQuiz(){
  const a = quiz.attempt; stopTime();
  a.ended = time(); a.status = "completed";
  const correct = quiz.results.filter(Boolean).length, total = quiz.ids.length;
  cache.history = [...(cache.history||[]), {id:a.id, menu:a.menu, era:a.era, correct, total, at:a.ended}].slice(-400);
  cache.queue.push(a); persist();
  const grade = total - correct <= 2 ? ["gold","silver","bronze"][total-correct] : "white";
  medalInfo = {id:a.id, grade, correct, total, menu:a.menu, era:a.era, mode: profile ? "saving" : "local"};
  diagnostic("quiz_end",{menu:a.menu, correct, total});
  quiz = null;
  openMedal();
  if (!sync()) flushLogs(true);
}
function leaveQuiz(){
  if (!quiz) return;
  if (quiz.attempt && quiz.results.length) {
    const a = quiz.attempt; stopTime(); a.ended = time(); a.status = "abandoned";
    if (a.questions.at(-1)?.choice === undefined) a.questions.pop();
    if (a.questions.length) { cache.queue.push(a); persist(); sync(); }
  }
  diagnostic("quiz_leave",{});
  quiz = null;
}
const GRADES = {gold:"金メダル！",silver:"銀メダル！",bronze:"銅メダル！",white:"白メダル"};
function openMedal(){
  $("medal-title").textContent = GRADES[medalInfo.grade];
  $("medal-stamp").className = "stamp " + medalInfo.grade;
  $("medal-stamp").querySelector("small").textContent = (D.explore[medalInfo.menu] || D.menus[medalInfo.menu])?.stamp || "";
  $("medal-score").textContent = `${medalInfo.total}もん中 ${medalInfo.correct}もん せいかい。しゅっぱつ しんこう！`;
  setMedal(medalInfo.mode);
  $("medal").showModal();
  const s = document.createElement("span"); speakable(s, `${GRADES[medalInfo.grade]} ${medalInfo.total}もんちゅう ${medalInfo.correct}もん せいかい。`);
  autoSpeak([s]);
  resize();
}
function setMedal(mode){
  if (!medalInfo) return; medalInfo.mode = mode;
  $("medal-status").textContent = ({saving:"記録を保存しています…", saved:"メダルを保存しました。ちょこまなの「今日の成果」に出ます。",
    done:"記録を保存しました。", retry:"保存できませんでした。通信を確認して、もう一度保存してください。",
    relink:"ちょこまなから開き直すと保存できます。", invalid:"この記録は保存できませんでした。",
    local:"この端末に記録しました（ちょこまなとは連携していません）。"})[mode] || "";
  $("medal-retry").hidden = !["retry"].includes(mode);
}
$("medal-retry").onclick = () => { setMedal("saving"); if (!sync()) setMedal("retry"); };
$("medal-close").onclick = () => { $("medal").close(); show("menu"); };
$("medal-again").onclick = () => { $("medal").close(); openStation(Math.max(0, eraIds().indexOf(medalInfo.era))); };

// ---------- 声で答える ----------
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let listener = null, spokenChoice = null;
function hira(s){ return String(s).normalize("NFKC").replace(/[ァ-ヶ]/g,c=>String.fromCharCode(c.charCodeAt(0)-0x60)); }
function squash(s){ return hira(s).replace(/[\s、。・「」『』（）()!?！？ー〜～]/g,"").replace(/(です|でした|だと思う|かな|じだい|時代|えき|駅)$/g,"").replace(/^(えっと|えーと|こたえは|答えは)/,""); }
function lev(a,b){ const d=[...Array(b.length+1).keys()]; for (let i=1;i<=a.length;i++){ let p=d[0]; d[0]=i; for (let j=1;j<=b.length;j++){ const t=d[j]; d[j]=Math.min(d[j]+1,d[j-1]+1,p+(a[i-1]===b[j-1]?0:1)); p=t; } } return d[b.length]; }
function matchSpeech(text){
  const q = quiz.q, said = squash(text);
  if (!said) return null;
  const scored = q.options.map(opt=>{
    const forms = [plain(q.label(opt)), q.say(opt), plain(q.label(opt)).replace(/（[^）]*）/g,"")].map(squash).filter(Boolean);
    let best = 0;
    for (const f of forms) {
      if (said === f || said.includes(f) || (f.length>=2 && f.includes(said) && said.length>=Math.min(2,f.length))) best = Math.max(best, 1);
      else best = Math.max(best, 1 - lev(said,f)/Math.max(said.length,f.length));
    }
    return {opt, best};
  }).sort((a,b)=>b.best-a.best);
  // いちばん近い選択肢が、ほかよりはっきり近いときだけ候補にする。
  if (scored[0].best >= .5 && scored[0].best - scored[1].best >= .15) return scored[0].opt;
  return null;
}
function stopListening(){ if (!listener) return; const l = listener; listener = null; clearTimeout(l.timer); try { l.rec.abort(); } catch {} $("mic").textContent = "🎙 "; $("mic").innerHTML = ruby("🎙 {声|こえ}で こたえる"); }
$("mic").onclick = () => {
  wake();
  if (!quiz || quiz.answered || !Recognition) return;
  if (listener) { try { listener.rec.stop(); } catch {} return; }
  stopSpeech(); $("voice-confirm").hidden = true;
  for (const b of $("choices").querySelectorAll("button")) b.classList.remove("cand");
  let rec; try { rec = new Recognition(); } catch { $("voice-status").textContent = "マイクを開けませんでした。"; return; }
  rec.lang = "ja-JP"; rec.interimResults = false; rec.continuous = false; rec.maxAlternatives = 3;
  const l = {rec, started:performance.now()}; listener = l;
  const fail = (msg, code) => { if (listener!==l) return; diagnostic("recognition",{outcome:"retry",code,ms:Math.round(performance.now()-l.started)}); stopListening(); $("voice-status").textContent = msg; };
  rec.onstart = () => { if (listener===l) { $("voice-status").textContent = "きいているよ。こたえを いってね。"; $("mic").textContent = "■ おわる"; clearTimeout(l.timer); l.timer = setTimeout(()=>fail("きこえなかったよ。もう一度おしてね。","timeout"),20000); } };
  rec.onresult = ev => {
    if (listener!==l) return;
    const res = ev.results[ev.resultIndex ?? 0]; if (!res?.isFinal) return;
    $("voice-status").textContent = "しらべています…";
    let choice = null, heard = res[0]?.transcript || "";
    for (const alt of Array.from(res)) { choice = matchSpeech(alt.transcript); if (choice) { heard = alt.transcript; break; } }
    diagnostic("recognition",{outcome:choice?"matched":"nomatch",ms:Math.round(performance.now()-l.started),heard_len:heard.length});
    stopListening();
    if (!choice) { $("voice-status").textContent = `「${heard}」と きこえたよ。もう一度いうか、こたえを おしてね。`; resize(); return; }
    spokenChoice = choice;
    $("voice-status").textContent = "";
    $("voice-heard").innerHTML = `「${esc(heard)}」→ <b>${ruby(quiz.q.label(choice))}</b>`;
    $("voice-confirm").hidden = false;
    for (const b of $("choices").querySelectorAll("button")) b.classList.toggle("cand", b.dataset.opt===choice);
    $("voice-accept").focus({preventScroll:true}); resize();
  };
  rec.onerror = e => fail(["not-allowed","service-not-allowed"].includes(e.error) ? "マイクを使えるようにしてから、もう一度おしてね。"
    : e.error==="network" ? "声の聞き取りの通信に失敗したよ。もう一度おしてね。" : "きこえなかったよ。もう一度おしてね。", e.error);
  rec.onend = () => fail("きこえなかったよ。もう一度おしてね。","no-result");
  l.timer = setTimeout(()=>fail("マイクを準備できなかったよ。","start-timeout"),12000);
  $("voice-status").textContent = "マイクを じゅんびしています…";
  try { rec.start(); } catch { fail("マイクを開けませんでした。","start-error"); }
};
$("voice-accept").onclick = () => { if (spokenChoice) answer(spokenChoice,"speech"); spokenChoice = null; };
$("voice-again").onclick = () => { $("voice-confirm").hidden = true; spokenChoice = null; $("mic").click(); };

// ---------- 本の問題メニュー ----------
function openBook(){
  show("book"); drawBook();
  if (!args.book && args.book_ready && !bookRequested) { bookRequested = true; send("book"); }
}
function drawBook(status){
  if (view !== "book") return;
  const ready = !!args.book;
  $("book-ui").hidden = !ready;
  $("book-msg").textContent = ready ? `市販の問題集（第2章 歴史）の問題です。★は本で重要とされている問題です。答えは3つから選びます。`
    : !args.book_ready ? "本の問題は、鍵（HISTORY_CONTENT_KEY）が設定されていないため使えません。おうちの人がStreamlitのSecretsに設定してください。"
    : status && status !== "book_ready" ? "本の問題を開けませんでした。鍵が正しいか確認してください。" : "本の問題を読みこんでいます…";
  if (!ready) { resize(); return; }
  $("book-sections").replaceChildren(...D.sections.map((s,i)=>{ const b=document.createElement("button"); b.type="button"; b.textContent=s; b.setAttribute("aria-pressed",String(i===bookSection)); b.onclick=()=>{bookSection=i; drawBook();}; return b; }));
  $("book-star").replaceChildren(...[[true,"★の問題だけ"],[false,"全部の問題"]].map(([v,t])=>{ const b=document.createElement("button"); b.type="button"; b.textContent=t; b.setAttribute("aria-pressed",String(v===bookStar)); b.onclick=()=>{bookStar=v; drawBook();}; return b; }));
  const pool = bookPool(D.sections[bookSection], bookStar);
  $("book-start").disabled = pool.length < 3;
  if (!$("book-list").hidden) drawBookList();
  resize();
}
function bookMenu(){ return "history.book." + D.section_keys[bookSection] + (bookStar ? ".star" : ".all"); }
$("open-book").onclick = () => { wake(); openBook(); };
$("book-list-toggle").onclick = () => { $("book-list").hidden = !$("book-list").hidden; if (!$("book-list").hidden) drawBookList(); resize(); };
function drawBookList(){
  const items = args.book.filter(i=>i.section===D.sections[bookSection] && (!bookStar || i.star));
  $("book-list").replaceChildren(...items.map(item=>{
    const d = document.createElement("details"), s = document.createElement("summary");
    s.textContent = `${item.id}${item.star?" ★":""}　${plain(item.parts[0].q || item.stem || "").slice(0,40)}…`;
    const body = document.createElement("div"); body.className = "note";
    body.innerHTML = (item.source?`<div class="source-box">${esc(item.source)}</div>`:"") + (item.stem?`<p>${esc(plain(item.stem))}</p>`:"")
      + (item.figure?`<p class="figure-note">図：${esc(plain(item.figure))}</p>`:"")
      + item.parts.map(p=>`<p>${esc(p.label)} ${p.q?esc(plain(p.q)):""} → <span class="ans">${esc(p.answer)}</span>　<small>${esc(p.id)}</small></p>`).join("")
      + (item.notes||[]).map(n=>`<p>※${esc(plain(n))}</p>`).join("") + (item.refs||[]).map(r=>`<p><b>参考：${esc(plain(r.title))}</b> ${esc(plain(r.body))}</p>`).join("");
    d.append(s, body); d.ontoggle = resize; return d;
  }));
}

// ---------- 江戸と今 ----------
const museum = ["深川江戸資料館の常設展示","https://www.kcf.or.jp/fukagawa/josetsu/"];
const cards = [
  {
    key:"home", tab:"建物", title:"家までの通り道",
    captions:["長屋の前の路地","集合住宅の共用廊下"],
    alts:["木造の長屋の戸が並ぶ細い路地","コンクリートの廊下に並ぶ玄関の戸"],
    marks:[[73,79],[52,80]],
    fact:"江戸の長屋では、家の前の細い道をみんなで使っていました。いまの集合住宅にも、みんなが通る廊下があります。",
    narration:"江戸の長屋では、家の前の細い路地を、みんなで通っていました。今の集合住宅にも、みんなで使う廊下があります。戸が並ぶ先に、どんな通り道が続いているか、見てみましょう。",
    museum:"建物の大きさだけでなく、家の戸がどちらを向いているかや、家の前にどんな通り道があるかにも注目。",
    source:[museum],
  },
  {
    key:"clothes", tab:"服装", title:"町へ出るときの服",
    captions:["着物に 帯を結ぶ","洋服に スニーカー"],
    alts:["江戸の町で木綿の着物を着て帯を結んだ人","現代の東京の通りでズボンとスニーカーをはく人"],
    marks:[[34,41],[34,89]],
    fact:"江戸の町では木綿の着物も着られていました。腰の帯で服をとめる姿と、いまの洋服の形を見くらべてみよう。",
    narration:"江戸の町には、木綿の着物を着た人がいました。腰には帯を結んでいます。今の二人は、洋服にスニーカー。腰まわりと足もとに、違いが見えますね。",
    museum:"人形や浮世絵を見るときは、腰の帯や足もとを見てみよう。",
    source:[["国立国会図書館「江戸時代の衣服と木綿」","https://crd.ndl.go.jp/reference/detail?page=ref_view&id=1000330312"]],
  },
  {
    key:"food", tab:"食べ物", example:"屋台とお店", title:"通りで食べる おそば",
    captions:["通りに出た そばの屋台","建物の中の そば屋"],
    alts:["通りにある木の屋台と、台の上のそば","室内のカウンターに置かれたそば"],
    marks:[[51,75],[49,74]],
    fact:"いまもおなじみのそば。江戸の深川では、通りに出た屋台でも食べられました。",
    narration:"どちらのお店にも、おそばがあります。江戸の深川では、通りに出た屋台でも食べられました。今のお店では、建物の中に入って食べます。",
    museum:"屋台や店の模型では、料理を出す台と、お客さんが立つ場所を見てみよう。",
    source:[museum],
  },
  {
    key:"meal", tab:"食べ物", example:"家の食事", title:"家で食べる ごはん",
    captions:["一人分の箱膳に ごはんと汁物","食卓に トーストと卵"],
    alts:["ごはん、汁物、野菜と箸をのせた木の箱膳","テーブルの上のトースト、目玉焼きと牛乳"],
    marks:[[49,86],[49,65]],
    fact:"江戸の暮らしにあった箱膳は、一人分の食器をしまう箱。ふたを返すと、食器をのせる台にもなりました。",
    narration:"江戸の食事が載っている木の箱を、はこぜんと呼びます。一人分の食器をしまっておき、食べるときには、ふたの上に食器を並べました。今の絵では、テーブルにお皿を並べています。",
    museum:"家の中を再現した展示では、茶わんや箸をどこに置いているか見てみよう。絵の献立は、どちらも一例です。",
    source:[museum,["練馬区立石神井公園ふるさと文化館「箱膳」","https://www.neribun.or.jp/archive/detail.cgi?id=202201301643526806"]],
  },
  {
    key:"water", tab:"水", title:"水を一杯 使うまで",
    captions:["井戸の水を 桶でくむ","台所の蛇口から 水が出る"],
    alts:["長屋の広場にある井戸と、縄についた桶","台所の流しの蛇口から出る水"],
    marks:[[53,56],[44,48]],
    fact:"深川の長屋には、みんなで使う井戸がありました。家の外へ出て、桶で水をくむ暮らしです。",
    narration:"江戸の深川には、長屋の人たちが一緒に使う井戸がありました。家の外へ出て、桶で水をくみます。今の台所では、蛇口を開くと、その場で水が出ます。",
    museum:"井戸を見かけたら、水をくむ道具にも注目。江戸には、川などから町に水を運ぶ「上水」もありました。",
    source:[museum,["東京都水道局「玉川上水の歴史」","https://www.waterworks.metro.tokyo.lg.jp/kouhou/pr/tamagawa/rekishishiritai/rekishi"]],
  },
  {
    key:"light", tab:"明かり", title:"夜の部屋の明かり",
    captions:["油の火でともす 行灯","天井の電気で 部屋を照らす"],
    alts:["木の枠に紙を張った行灯のまわりが、ほのかに明るい部屋","天井の照明で部屋全体が明るい現代の和室"],
    marks:[[29,70],[52,9]],
    fact:"行灯は、油を使った小さな火の明かり。夜でも、明るいところは行灯の近くに集まります。",
    narration:"江戸の夜の部屋に置かれているのは、あんどんです。油に火をともすと、そのまわりがほのかに明るくなります。今の部屋では、天井の照明が、部屋全体を照らしています。",
    museum:"行灯があったら、紙を張った枠の形と、床に置いたときの高さを見てみよう。",
    source:[["国立科学博物館「行灯」","https://www.kahaku.go.jp/exhibitions/vm/past_parmanent/rikou/power/andon.html"]],
  },
  {
    key:"work", tab:"仕事", title:"大工さんが 木をけずる",
    captions:["手で動かす かんな","モーターで刃が動く 電動かんな"],
    alts:["職人が木の板を手かんなで削り、削りくずが出ている","現代の職人が電動かんなを板の上で動かしている"],
    marks:[[63,72],[61,73]],
    fact:"木の表面をなめらかにする仕事は今もあります。手で動かすかんなに加え、今は電動の道具も使われます。",
    narration:"大工さんが、かんなで木の表面を削っています。江戸の絵では、手で道具を引いていますね。今の絵では、モーターで刃が動く道具を使っています。",
    museum:"職人の仕事場では、何を作る場所かを道具から想像してみよう。かんなは木の表面を削るための道具です。",
    source:[["竹中大工道具館「鉋」","https://www.dougukan.jp/index.php/tools/24"]],
  },
  {
    key:"horse", tab:"移動", example:"馬と車", title:"道を進む 馬と車",
    captions:["街道で人や荷物を運ぶ 馬","道路で人を運ぶ 自動車"],
    alts:["江戸時代の街道で旅をする人を乗せた馬","舗装された現代の道を通る自動車"],
    marks:[[38,55],[51,59]],
    fact:"江戸の街道には、人や荷物を馬で運ぶ仕事がありました。いまは道路を車が、線路を電車が走ります。",
    narration:"江戸の街道では、人や荷物を馬で運ぶことがありました。今の道では、車が人を乗せて走っています。馬の足と、車のタイヤにも注目してみましょう。",
    museum:"旅の絵があったら、歩く人や馬を探してみよう。馬はだれでも町中で乗れたわけではありません。",
    source:[["国土交通省「街道、宿場町について」","https://www.mlit.go.jp/tagengo-db/common/001555277.pdf"],
            ["国土交通省「近世の道」","https://www.mlit.go.jp/road/michi-re/3-6.htm"]],
  },
  {
    key:"travel", tab:"移動", example:"街道と電車", title:"江戸から 遠くへ",
    captions:["日本橋から 街道を歩く旅","東京駅から 新幹線の旅"],
    alts:["木の日本橋を荷物を持って歩く江戸時代の旅人","現代の東京の駅でホームに停まる新幹線"],
    marks:[[55,61],[76,49]],
    fact:"江戸の東海道は日本橋から始まりました。いま、電車で遠くへ行くときは駅から出発します。",
    narration:"江戸の東海道は、日本橋から始まりました。橋を渡って、街道を歩いて旅をします。今の絵では、東京駅から新幹線に乗って、遠くへ出かけます。",
    museum:"日本橋の模型があったら、橋の上だけでなく、橋の先に道がどちらへ続くかにも注目。",
    source:[["国土交通省「江戸街道プロジェクト」","https://wwwtb.mlit.go.jp/kanto/kankou/kankou/edokaidoportal/introduction/index.html"],
            ["江戸東京博物館の常設展","https://www.edo-tokyo-museum.or.jp/p-exhibition/"]],
  },
  {
    key:"printing", tab:"産業", title:"同じ絵を 何枚も作る",
    captions:["木の版から 手で摺る","印刷機で 紙に印刷する"],
    alts:["木の版を使い版画を紙に摺る江戸の職人","現代の印刷機から出てきた、絵が印刷された紙"],
    marks:[[39,60],[51,76]],
    fact:"江戸では、木の板に彫った絵を紙に摺り、同じ絵を何枚も作りました。いまは機械で印刷する方法もあります。",
    narration:"江戸では、木の板に絵を彫って、紙にうつしました。一枚ずつ手で仕上げても、同じ絵を何枚も作れます。今は、印刷機で絵を紙にうつす方法もあります。",
    museum:"浮世絵を見たら、同じ絵を別の人にも届けるためにどう作ったのか、想像してみよう。",
    source:[["東京都「江戸木版画」","https://www.dento-tokyo.metro.tokyo.lg.jp/items/36.html"]],
  },
  {
    key:"school", tab:"学び", title:"文字をならう場所",
    captions:["寺子屋で 筆を使って書く","小学校で 鉛筆を使って書く"],
    alts:["畳の部屋で、低い机に向かい筆で文字を書く江戸の子どもたち","学校の机といすで、鉛筆を使ってノートに書く子どもたち"],
    marks:[[19,77],[31,80]],
    fact:"江戸の寺子屋では、子どもたちが文字の読み書きなどを習いました。机の高さや、手に持つ道具を見くらべてみよう。",
    narration:"江戸では、寺子屋で文字の読み書きを習う子どもたちがいました。畳に座り、低い机の上で筆を使います。今の教室では、椅子に座って、鉛筆でノートに書いています。",
    museum:"勉強の道具があったら、筆の先や墨をする道具にも注目してみよう。",
    source:[["国立歴史民俗博物館「こどもれきはく」","https://www.rekihaku.ac.jp/kids/outline/others/index.html"]],
  },
  {
    key:"shopping", tab:"買い物", title:"野菜を買いに",
    captions:["かごをかついで 野菜を売り歩く","スーパーの棚から 野菜を選ぶ"],
    alts:["肩に棒をのせ、その両端に野菜のかごを下げて売る人","スーパーの野菜売り場で買い物をする人"],
    marks:[[17,66],[34,48]],
    fact:"江戸には、野菜をかごに入れ、町を売り歩く人がいました。いまのスーパーでは、買う人がお店へ出かけます。",
    narration:"江戸の町を、野菜を売る人が歩いています。肩にのせた棒の両端には、野菜のかごが下がっています。今は、スーパーへ行くと、棚に並んだ野菜を自分で選べます。",
    museum:"商売の模型や絵では、どんな入れ物で商品を運んだかを見てみよう。",
    source:[["江戸東京博物館の常設展","https://www.edo-tokyo-museum.or.jp/p-exhibition/"]],
  },
  {
    key:"mail", tab:"連絡", title:"遠くの人に ことばを届ける",
    captions:["飛脚が 手紙を運ぶ","スマートフォンで メッセージを送る"],
    alts:["包みを持ち、街道を歩く江戸時代の飛脚","歩道でスマートフォンを手に持つ現代の人"],
    marks:[[38,46],[55,29]],
    fact:"江戸には、手紙や小さな荷物を運ぶ飛脚がいました。いまは、文字だけならスマートフォンで送ることもできます。",
    narration:"江戸で遠くの人に手紙を届ける仕事をしたのが、飛脚です。紙に書いたことばを、人が運んで届けました。今は、スマートフォンで文字を送る方法もあります。",
    museum:"旅人や飛脚の絵があったら、何を持ち、どんなものを足にはいているかを見てみよう。",
    source:[["国土交通省「飛脚は東海道を何日くらいかかったの？」","https://www.ktr.mlit.go.jp/yokohama/tokaido/02_tokaido/04_qa/index4/answer7.htm"]],
  },
  {
    key:"fire", tab:"火事", title:"町を 火事から守る",
    captions:["火の見やぐらから 町を見張る","通報を受けて 消防車が出動する"],
    alts:["木造の町並みの上にそびえる火の見やぐら","現代の消防署に停まる赤い消防車"],
    marks:[[73,32],[51,65]],
    fact:"江戸では、高い火の見やぐらから町を見張り、火事を見つけると鐘などで知らせました。いまは通報を受けて消防車が出動します。",
    narration:"江戸の町には、まわりの家より高い、火の見やぐらがありました。火事を見つけると、鐘などを鳴らして知らせました。今は通報を受けると、消防車が現場へ向かいます。",
    museum:"火の見やぐらがあったら、まわりの家と高さを見くらべてみよう。",
    source:[museum,["港区立郷土歴史館「発掘された火の見やぐら」","https://www.minato-rekishi.com/pdf/shiryokandayori-068.pdf"]],
  },
];
function openEdo(){
  show("edo");
  const topics = new Map(); for (const c of cards) { if (!topics.has(c.tab)) topics.set(c.tab,[]); topics.get(c.tab).push(c); }
  $("edo-tabs").replaceChildren(...[...topics].map(([tab,list])=>{ const b=document.createElement("button"); b.type="button"; b.textContent=tab; b.dataset.tab=tab; b.onclick=()=>showEdo(list[0],true,topics); return b; }));
  showEdo(edoCurrent || cards[0], false, topics);
}
function showEdo(card, announce, topics){
  wake(); edoCurrent = card;
  for (const b of $("edo-tabs").children) b.setAttribute("aria-pressed", String(b.dataset.tab===card.tab));
  const opts = topics.get(card.tab);
  $("edo-examples").replaceChildren(...(opts.length>1 ? opts.map(o=>{ const b=document.createElement("button"); b.type="button"; b.textContent=o.example; b.setAttribute("aria-pressed",String(o===card)); b.onclick=()=>showEdo(o,true,topics); return b; }) : []));
  $("edo-title").textContent = card.title;
  const pic = D.edo[card.key];
  [...$("edo-pair").querySelectorAll("figure")].forEach((f,i)=>{ const img=f.querySelector("img"); if (pic) setImg(img,pic); img.alt=card.alts[i]; f.querySelector("figcaption").textContent=card.captions[i]; });
  const fact = $("edo-fact"); fact.innerHTML = `<span class="k" data-say="${esc(card.narration)}">${esc(card.fact)}</span>`;
  $("edo-museum").textContent = card.museum;
  $("edo-sources").innerHTML = card.source.map(([t,u])=>`<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(t)}</a>`).join("　");
  diagnostic("edo",{card:card.key});
  if (announce) autoSpeak([fact]);
  resize();
}
$("edo-read").onclick = () => speakEl([$("edo-fact")]);

// ---------- 学習時間 ----------
function wake(){
  const now = Date.now(); lastActivity = now;
  if (quiz?.attempt) {
    if (activeSince && now - activeSince > 170000) { quiz.attempt.intervals.push([new Date(activeSince).toISOString(), new Date(now).toISOString()]); activeSince = now; }
    if (!activeSince) activeSince = now;
  }
  clearTimeout(idleTimer); idleTimer = setTimeout(stopTime, IDLE);
}
function stopTime(){
  if (activeSince && quiz?.attempt) {
    const end = Math.min(Date.now(), lastActivity + 60000);
    if (end > activeSince) quiz.attempt.intervals.push([new Date(activeSince).toISOString(), new Date(end).toISOString()]);
  }
  activeSince = null;
}
document.addEventListener("pointerdown", wake, {passive:true});
document.addEventListener("visibilitychange", () => { if (document.hidden) { stopTime(); stopSpeech(); stopListening(); diagnostic("hidden",{}); flushLogs(true); } else diagnostic("visible",{}); });

// ---------- 設定とボタン ----------
function saveSettings(){ save("settings", settings); }
$("voice").onchange = () => { settings.voice = $("voice").checked; if (!settings.voice) stopSpeech(); saveSettings(); diagnostic("setting",{voice:settings.voice}); };
$("rate").onchange = () => { settings.rate = Number($("rate").value); saveSettings(); diagnostic("setting",{rate:settings.rate}); };
$("volume").oninput = () => { settings.volume = Number($("volume").value); if (!settings.volume) stopSpeech(); };
$("volume").onchange = saveSettings;
$("retry").onclick = () => { if (profile && hello!=="relink" && cache?.queue.length) sync(); else send("hello"); updateConnection(); };
$("lookup-go").onclick = () => openLookup($("lookup-id").value.trim());
function openLookup(id){
  if (!id) return;
  if (id.startsWith("history.book.") && !args.book) {
    document.querySelector("details.parents").open = true;
    if (args.book_ready) { waitingLookup = id; if (!bookRequested && send("book")) bookRequested = true; }
    $("lookup-msg").textContent = args.book_ready ? "本の問題を読みこんでいます。少し待ってから、もう一度おしてください。" : "本の問題の鍵が設定されていません。";
    resize(); return;
  }
  const q = makeQuestion(id);
  if (!q) { $("lookup-msg").textContent = "その問題IDは見つかりませんでした。"; resize(); return; }
  $("lookup-msg").textContent = "";
  startQuiz(null, id);
}
function download(name, data){
  const url = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
  const a = document.createElement("a"); a.href = url; a.download = name; a.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
}
$("export-log").onclick = () => download("history-ui-network-log.json",{version:D.version,build:args.build,records:load("ui-log")||[]});
$("export-records").onclick = () => download("history-records.json",{version:D.version,owner,records:cache,trip:bag});

$("homeH").onclick=()=>{leaveQuiz();study=null;show("menu")};
function init(){
  D = args.data;
  if (args.speech_speed && !load("settings")?.rate_set) settings.rate = args.speech_speed;
  $("rate").innerHTML = RATES.map(([label,v])=>`<option value="${v}">${plain(label)}</option>`).join("");
  $("rate").value = String(RATES.reduce((b,r)=>Math.abs(r[1]-settings.rate)<Math.abs(b-settings.rate)?r[1]:b, 1));
  settings.rate = Number($("rate").value);
  $("voice").checked = settings.voice; $("voice").disabled = !canSpeak; $("volume").value = settings.volume;
  rubyAll();
  synth?.getVoices?.();
  diagnostic("ui_ready",{build:args.build, touch:navigator.maxTouchPoints>0, width:window.innerWidth, speech:canSpeak, recognition:!!Recognition,
                         photos:Object.keys(D.photos).length, book_ready:!!args.book_ready, load_ms:Math.round(performance.now())});
  selectOwner("local");
  show("menu");
  send("hello");
  if (args.open_question) setTimeout(()=>openLookup(args.open_question), 0);
  setInterval(()=>flushLogs(false), 60000);
}
new ResizeObserver(resize).observe(document.body);
post("componentReady",{apiVersion:1});
</script>
</body>
</html>
"""


# ---- Supabase -----------------------------------------------------------------------------
def request(path, body):
    base = setting("SUPABASE_URL").rstrip("/")
    key = setting("SUPABASE_SERVICE_ROLE_KEY") or setting("SUPABASE_SECRET_KEY")
    headers = {"apikey": key, "Content-Type": "application/json"}
    if not key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {key}"
    req = Request(f"{base}/rest/v1/{path}", json.dumps(body, ensure_ascii=False).encode(), headers, method="POST")
    with urlopen(req, timeout=11) as response:
        data = response.read()
        return json.loads(data) if data else None


@st.cache_data(ttl=3600, show_spinner=False)
def publish_catalog(base, revision, book_ready):
    book = book_or_none()[0] if book_ready else None
    rows = list(catalog(book, book_parts(book)))
    for start in range(0, len(rows), 200):
        batch = rows[start:start + 200]
        result = request("rpc/cm_history_publish_catalog_v1", {"p_rows": batch})
        if not isinstance(result, dict) or result.get("received") != len(batch):
            raise RuntimeError("missing catalog confirmation")
    return len(rows)


def database_error(error):
    fields = {"http_status": error.code}
    try:
        problem = json.loads(error.read(8192))
    except (ValueError, OSError):
        return fields, False
    if not isinstance(problem, dict):
        return fields, False
    db_code = problem.get("code")
    if isinstance(db_code, str) and re.fullmatch(r"[A-Z0-9]{5,8}", db_code):
        fields["db_code"] = db_code
    message = problem.get("message")
    for label, description in (("event_write", "history event write failed"),
                               ("medal_write", "history medal write failed"),
                               ("unverified_profile", "unverified profile")):
        if message == description:
            fields["failure"] = label
    if db_code == "PGRST202":
        fields["failure"] = "sql_not_applied"
    return fields, db_code == "42501" and message == "unverified profile"


def clean_log_rows(rows):
    """画面・通信ログは、決まった形の小さな値だけを受け取る。"""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 300:
        raise ValueError("invalid log rows")
    out = []
    for row in rows:
        if not isinstance(row, dict) or len(row) > 16:
            raise ValueError("invalid log row")
        clean = {}
        for key, value in row.items():
            if not isinstance(key, str) or not re.fullmatch(r"[a-z_]{1,24}", key):
                raise ValueError("invalid log key")
            if isinstance(value, str):
                value = value[:120]
            elif not (value is None or isinstance(value, (bool, int, float))):
                raise ValueError("invalid log value")
            clean[key] = value
        out.append(clean)
    return out


def process(message, state, configured):
    ident = str(UUID(message["id"]))
    if state.get("ack", {}).get("id") == ident:
        return False
    started = perf_counter()
    result = {"id": ident, "status": "retry"}
    stage = "connection"
    try:
        action = message["action"]
        if action == "hello":
            device = message["device"]
            if not re.fullmatch(r"[0-9a-f]{64}", device):
                raise ValueError("invalid device")
            if not configured:
                result["status"] = "local"
            else:
                proof = hashlib.sha256(("chokomana:history:" + device).encode()).hexdigest()
                ticket = state.get("ticket")
                stage = "claim"
                data = request("rpc/cm_history_claim_v1", {
                    "p_device_hash": proof,
                    "p_ticket_hash": hashlib.sha256(ticket.encode()).hexdigest() if ticket else None,
                }) or {}
                profile = data.get("profile_id")
                if profile:
                    state.update(profile=str(UUID(profile)), proof=proof, assignment=data.get("assignment"))
                    result["status"] = "linked"
                else:
                    for key in ("profile", "proof", "assignment"):
                        state.pop(key, None)
                    result["status"] = "invalid_ticket" if ticket else "local"
                state.pop("ticket", None)
                if "cm_launch" in st.query_params:
                    del st.query_params["cm_launch"]
        elif action == "book":
            stage = "book"
            book, why = book_or_none()
            state["book_wanted"] = book is not None
            result["status"] = "book_ready" if book else "book_" + why
        elif action == "sync":
            profile = state["profile"]
            if profile != message.get("profile"):
                raise PermissionError("invalid owner")
            raw = message["attempt"]
            stage = "record_validation"
            needs_book = (str(raw.get("menu", "")).startswith("history.book.")
                          or EXPLORE_MENUS.get(raw.get("menu"), {}).get("level", 1) >= 2)
            book, _ = book_or_none() if needs_book else (None, "")
            events, medal = build_records(raw, profile, book_parts(book), state.get("assignment"))
            stage = "record_save"
            saved = request("rpc/cm_history_save_v1", {"p_device_hash": state["proof"], "p_profile": profile,
                                                       "p_events": events, "p_medal": medal})
            if not saved or saved.get("attempt_id") != raw["id"]:
                raise RuntimeError("missing save confirmation")
            result.update(status="saved", attempt_id=saved["attempt_id"], medal_saved=medal is not None)
        elif action == "log":
            profile = state.get("profile")
            if not profile or profile != message.get("profile"):
                raise PermissionError("not linked")
            stage = "log_save"
            rows = clean_log_rows(message.get("rows"))
            request("rpc/cm_history_log_v1", {"p_device_hash": state["proof"], "p_profile": profile,
                                              "p_build": str(message.get("build", ""))[:40], "p_rows": rows})
            result.update(status="logged", count=len(rows))
        else:
            raise ValueError("invalid action")
    except (ValueError, TypeError, KeyError, PermissionError, IndexError, StopIteration):
        result["status"] = "invalid"
    except HTTPError as error:
        fields, relink = database_error(error)
        result.update(fields)
        logging.getLogger(__name__).warning("History %s failed: %s", stage, fields)
        if relink:
            result["status"] = "relink"
    except (OSError, RuntimeError):
        logging.getLogger(__name__).warning("History persistence unavailable at %s", stage)
    result["stage"] = stage
    result["server_ms"] = round((perf_counter() - started) * 1000)
    state["ack"] = result
    return True


# ── 読み上げの音声（2026-12-24、ちょこまな共通） ──────────────────────────────
# 端末の合成音声はアプリからイントネーションを指定できず、読みや高低がくずれることがある。
# そこで、読み上げをクラウドの日本語音声（Azure AI Speech。Supabase の Edge Function「chokomana-tts」経由）で行う。
# ・画面側は speechSynthesis.speak / cancel を包むだけなので、各画面の読み上げ処理（カラオケ表示・速度・聞き終わりの判定）はそのまま動く。
# ・一度作った音声は Supabase に保存して使い回す（同じ文は2回目から通信1回・Azure の文字数は増えない）。
# ・音声が取れないとき（未設定・通信失敗）は、これまでどおり端末の音声で読む。
# ・無料枠を使い切ったときは新しい音声を作りに行かず、保存済みの文だけクラウド音声、新しい文は端末の音声で読む（来月に自動で戻る）。
# ・Azure のキーは Supabase 側だけに置く。ここで画面に渡すのは、日替わりの合言葉（キーそのものではない）だけ。
CM_CLOUD_TTS_JS = r"""/* ちょこまな共通：読み上げをクラウドの日本語音声（Azure、Supabase の chokomana-tts 経由）に切り替える。
   既存の speechSynthesis.speak / cancel をそのまま包むので、各アプリの読み上げ処理は変えない。
   音声が取れないとき（未設定・通信失敗）は、これまでどおり端末の音声で読む。
   無料枠を使い切ったとき（limited）は新しい音声を作りに行かず、保存済みの文だけクラウド音声、新しい文は端末の音声で読む。 v2 */
(()=>{
 if(window.cmCloudTts)return;
 const api=window.cmCloudTts={active:false,maxWait:2200,prefetch(){},configure(){}};
 const synth=window.speechSynthesis;
 if(!synth||typeof SpeechSynthesisUtterance==='undefined'||typeof fetch!=='function'||typeof Audio==='undefined')return;
 const proto=Object.getPrototypeOf(synth);
 const native={speak:synth.speak.bind(synth),cancel:synth.cancel.bind(synth),pause:synth.pause.bind(synth),resume:synth.resume.bind(synth)};
 const nativeFlag=name=>{try{return !!Object.getOwnPropertyDescriptor(proto,name).get.call(synth)}catch(e){return false}};
 let cfg=null,info=null,pingAt=0,pinging=null,failures=0,retryAt=0,postAt=0;
 let queue=[],current=null,serial=0,audio=null;
 const clips=new Map();
 const clean=t=>String(t??'').normalize('NFC').replace(/[\u0000-\u001f\u007f]/g,' ').replace(/\s+/g,' ').trim();
 const usable=t=>!!t&&!!info&&t.length<=(info.max||600)&&/[\p{L}\p{N}]/u.test(t);
 const japanese=u=>u.lang?/^ja/i.test(u.lang):/[\u3040-\u30ff\u4e00-\u9fff]/.test(u.text||'');
 const clamp=(v,lo,hi)=>Math.min(hi,Math.max(lo,Number.isFinite(+v)?+v:1));
 function setActive(){api.active=!!(cfg&&info&&info.enabled&&Date.now()>=retryAt)}
 function ping(force){
  if(!cfg||pinging)return pinging;
  if(!force&&info&&Date.now()-pingAt<(info.enabled?(info.limited?600000:1800000):120000))return null;
  pingAt=Date.now();
  pinging=fetch(cfg.url,{cache:'no-store'}).then(r=>r.ok?r.json():null).then(j=>{if(j&&typeof j.enabled==='boolean'){info=j;setActive()}}).catch(()=>{}).finally(()=>{pinging=null});
  return pinging;
 }
 api.configure=c=>{
  if(!c||typeof c.url!=='string'||typeof c.token!=='string'||!/^(https:\/\/|http:\/\/(127\.0\.0\.1|localhost)[:\/])/.test(c.url))return;
  const changed=!cfg||cfg.url!==c.url;
  cfg={url:c.url,token:c.token};
  if(changed)info=null;
  setActive();ping(changed);
 };
 addEventListener('message',e=>{const d=e.data;if(d&&d.type==='streamlit:render'&&d.args&&d.args.cm_tts)api.configure(d.args.cm_tts)});
 function trouble(status){
  if(status===503){if(info)info.enabled=false;pingAt=Date.now()}
  else if(status===401)retryAt=Date.now()+600000;
  else if(++failures>=3){failures=0;retryAt=Date.now()+120000}
  setActive();
  if(retryAt>Date.now())setTimeout(setActive,retryAt-Date.now()+50);
 }
 async function sha256(text){
  if(!(window.crypto&&crypto.subtle))return null;
  const b=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(text));
  return [...new Uint8Array(b)].map(x=>x.toString(16).padStart(2,'0')).join('');
 }
 async function download(text){
  try{
   const hash=await sha256(info.voice+'\n'+text).catch(()=>null);
   if(hash&&info.base){
    const r=await fetch(info.base+hash+'.mp3').catch(()=>null);
    if(r&&r.ok){const b=await r.blob();if(b.size>200){failures=0;return URL.createObjectURL(b)}}
   }
   // 無料枠を使い切っている間・混み合っている間は、新しい音声を作りに行かない（待たせずに端末の音声で読む）。
   if(info.limited||Date.now()<postAt)return null;
   const r=await fetch(cfg.url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text,token:cfg.token})});
   if(r.status===429){
    const j=await r.json().catch(()=>null);
    if(j&&j.error==='busy')postAt=Date.now()+Math.min(300,Math.max(10,+j.retry||30))*1000;
    else{info.limited=true;pingAt=Date.now()}
    return null;
   }
   if(!r.ok){trouble(r.status);return null}
   const b=await r.blob();
   if(b.size<=200){trouble(0);return null}
   failures=0;return URL.createObjectURL(b);
  }catch(e){trouble(0);return null}
 }
 function load(raw){
  const text=clean(raw);
  if(!api.active||!usable(text))return Promise.resolve(null);
  let p=clips.get(text);
  if(p){clips.delete(text);clips.set(text,p);return p}
  p=download(text).then(url=>{if(!url)clips.delete(text);return url});
  clips.set(text,p);
  if(clips.size>80){const [old,op]=clips.entries().next().value;clips.delete(old);op.then(u=>{if(u&&!(current&&current.url===u))URL.revokeObjectURL(u)})}
  return p;
 }
 api.prefetch=list=>{
  if(!api.active)return;
  (Array.isArray(list)?list:[list]).slice(0,8).forEach(t=>{load(t)});
 };
 function fire(u,type,init){
  let ev=null;
  const base={utterance:u,charIndex:0,charLength:0,elapsedTime:0,name:''};
  try{ev=type==='error'?new SpeechSynthesisErrorEvent('error',{...base,...init}):new SpeechSynthesisEvent(type,{...base,...init})}
  catch(e){
   ev=new Event(type);
   for(const [k,v] of Object.entries({...base,...init}))try{Object.defineProperty(ev,k,{value:v})}catch(x){}
  }
  try{u.dispatchEvent(ev)}catch(e){}
 }
 function stopAudio(){
  if(!audio)return;
  audio.onplaying=audio.onended=audio.onerror=null;
  try{audio.pause()}catch(e){}
  audio.removeAttribute('src');
 }
 function finish(c){
  clearInterval(c.timer);
  if(current===c)current=null;
  pump();
 }
 function useNative(c){
  if(current!==c)return;
  c.native=true;
  let guard=null;
  const done=()=>{clearTimeout(guard);c.u.removeEventListener('end',done);c.u.removeEventListener('error',done);finish(c)};
  c.u.addEventListener('end',done);c.u.addEventListener('error',done);
  guard=setTimeout(done,4000+String(c.u.text||'').length*450);
  try{native.speak(c.u)}catch(e){done()}
 }
 function play(c,url){
  const u=c.u,text=String(u.text||''),a=audio??=new Audio();
  stopAudio();
  c.url=url;
  const rate=clamp(u.rate,.5,3);
  a.preload='auto';a.src=url;
  try{a.preservesPitch=true}catch(e){}
  a.defaultPlaybackRate=rate;a.playbackRate=rate;
  try{a.volume=clamp(u.volume,0,1)}catch(e){}
  let last=-1;
  a.onplaying=()=>{
   if(current!==c||c.started)return;
   c.started=true;c.at=performance.now();
   a.playbackRate=rate;
   fire(u,'start');
   c.timer=setInterval(()=>{
    if(current!==c||!(a.duration>0)||!Number.isFinite(a.duration))return;
    const i=Math.min(text.length-1,Math.floor(text.length*a.currentTime/a.duration));
    if(i>last){last=i;fire(u,'boundary',{charIndex:i,charLength:1,name:'word',elapsedTime:(performance.now()-c.at)/1000})}
   },90);
  };
  a.onended=()=>{
   if(current!==c)return;
   stopAudio();
   fire(u,'end',{charIndex:text.length,elapsedTime:(performance.now()-(c.at||performance.now()))/1000});
   finish(c);
  };
  a.onerror=()=>{
   if(current!==c)return;
   stopAudio();
   if(!c.started){useNative(c);return}
   fire(u,'error',{error:'synthesis-failed'});finish(c);
  };
  try{
   const p=a.play();
   if(p&&p.catch)p.catch(()=>{if(current===c&&!c.started){stopAudio();useNative(c)}});
  }catch(e){stopAudio();useNative(c)}
 }
 function pump(){
  if(current||!queue.length)return;
  const c=current={u:queue.shift(),id:++serial,started:false,native:false,paused:false,timer:null,url:null};
  if(!api.active){useNative(c);return}
  let decided=false;
  const wait=setTimeout(()=>{if(!decided&&current===c){decided=true;useNative(c)}},api.maxWait);
  load(c.u.text).then(url=>{
   if(decided||current!==c)return;
   decided=true;clearTimeout(wait);
   if(url)play(c,url);else useNative(c);
  });
 }
 synth.speak=function(u){
  if(cfg)ping(false);
  if(!(u instanceof SpeechSynthesisUtterance)||!japanese(u)||(!api.active&&!current&&!queue.length))return native.speak(u);
  queue.push(u);
  if(api.active)load(u.text);
  pump();
 };
 synth.cancel=function(){
  const c=current,waiting=queue;
  queue=[];current=null;serial++;
  if(c&&!c.native){
   clearInterval(c.timer);stopAudio();
   setTimeout(()=>fire(c.u,'error',{error:c.started?'interrupted':'canceled'}),0);
  }
  waiting.forEach(u=>setTimeout(()=>fire(u,'error',{error:'canceled'}),0));
  return native.cancel();
 };
 synth.pause=function(){
  if(current&&!current.native&&current.started&&audio&&!audio.paused){current.paused=true;try{audio.pause()}catch(e){}}
  return native.pause();
 };
 synth.resume=function(){
  if(current&&!current.native&&current.paused&&audio){current.paused=false;const p=audio.play();if(p&&p.catch)p.catch(()=>{})}
  return native.resume();
 };
 try{
  Object.defineProperty(synth,'speaking',{configurable:true,get:()=>!!current||nativeFlag('speaking')});
  Object.defineProperty(synth,'pending',{configurable:true,get:()=>queue.length>0||nativeFlag('pending')});
  Object.defineProperty(synth,'paused',{configurable:true,get:()=>!!(current&&current.paused)||nativeFlag('paused')});
 }catch(e){}
})();"""

_CM_TTS_FAILED_AT = [0.0]

@st.cache_data(ttl=3600, show_spinner=False)
def _cm_tts_shared_secret(url, _key):
    import json as _json, urllib.request as _request
    headers = {'apikey': _key, 'Accept': 'application/json'}
    if _key.startswith('eyJ'):
        headers['Authorization'] = 'Bearer ' + _key
    request = _request.Request(url + '/rest/v1/chokomana_tts_config?select=secret&limit=1', headers=headers)
    with _request.urlopen(request, timeout=6) as response:
        rows = _json.loads(response.read().decode('utf-8'))
    return str(rows[0]['secret'])

def cm_tts_config(url, key):
    import hmac as _hmac, hashlib as _hashlib, time as _time
    from datetime import datetime as _dt, timezone as _tz
    url = str(url or '').strip().rstrip('/'); key = str(key or '').strip()
    if not url or not key or _time.time() - _CM_TTS_FAILED_AT[0] < 300:
        return None
    try:
        shared = _cm_tts_shared_secret(url, key)
    except Exception:
        _CM_TTS_FAILED_AT[0] = _time.time()
        return None
    day = _dt.now(_tz.utc).strftime('%Y-%m-%d')
    return {'url': url + '/functions/v1/chokomana-tts',
            'token': _hmac.new(shared.encode(), ('cm-tts:' + day).encode(), _hashlib.sha256).hexdigest()}


def _cm_cloud_tts_frontend(frontend, config=None):
    # 画面のどのプログラムよりも先に読み込む（最初の <script> の前に入れる）。
    # config を渡したときは、その場で接続先を教える（部品の引数で受け取れない画面用）。
    extra = ''
    if config:
        import json as _json
        extra = '<script>window.cmCloudTts&&cmCloudTts.configure(' + _json.dumps(config) + ')</script>\n'
    cut = frontend.index('<script>')
    return frontend[:cut] + '<script>' + CM_CLOUD_TTS_JS + '</script>\n' + extra + frontend[cut:]


PAGE = _cm_cloud_tts_frontend(PAGE)


@st.cache_resource(show_spinner=False)
def frontend_folder(page):
    folder = TemporaryDirectory(prefix="chokomana_history_")
    (Path(folder.name) / "index.html").write_text(page, encoding="utf-8")
    return folder


def hub_return_url():
    hub = setting("CHOKOMANA_HOME_URL", HUB_URL)
    parts = urlsplit(hub if https(hub) else HUB_URL)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "cm_plan_return"]
    query.append(("cm_plan_return", "1"))
    return urlunsplit(parts._replace(query=urlencode(query)))


def book_payload(book):
    """画面へ送る本の問題。問題IDを各小問につける。"""
    out = []
    for item in book:
        parts = []
        for index, part in enumerate(item["parts"]):
            label = part["label"] or ""
            short = re.sub(r"[^0-9A-Za-z]", "", label.translate(str.maketrans("①②③④⑤⑥⑦⑧⑨", "123456789")))
            parts.append(dict(part, id="history.book." + item["id"] + "." + (short or str(index + 1))))
        out.append(dict(item, parts=parts))
    return out


STATIC_DATA = dict(
    eras=ERAS, people=PEOPLE, photos=PHOTOS, edo=EDO_PICTURES, photo_bin=PHOTO_BIN_NAME,
    menus={k: {key: v[key] for key in ("label", "category", "level", "stamp") if key in v}
           | {"section": v.get("section"), "star_only": v.get("star_only")} for k, v in MENUS.items()},
    sections=SECTIONS, section_keys=SECTION_KEYS, version=VERSION, quiz_count=QUIZ_COUNT,
    words=WORDS, book_counts=BOOK_ERA_COUNTS, explore={k: {key: v[key] for key in ("level", "level_label", "count", "book_count", "stamp", "label")}
                          for k, v in EXPLORE_MENUS.items()},
)


def main():
    st.set_page_config(page_title="ちょこまな｜しゃかい・れきし", page_icon="🚉", layout="wide",
                       initial_sidebar_state="collapsed")
    st.markdown("<style>.block-container{max-width:1050px;padding:1.2rem .7rem}"
                "header[data-testid='stHeader']{background:transparent}"
                # 透明なヘッダーが上のボタンに重なって押せなくなるので、ヘッダーは押す対象から外す（中のボタンだけ残す）。
                "header[data-testid='stHeader'],header[data-testid='stHeader'] div{pointer-events:none}"
                "header[data-testid='stHeader'] button,header[data-testid='stHeader'] a{pointer-events:auto}</style>", unsafe_allow_html=True)
    state = st.session_state.setdefault("history", {})
    ticket = st.query_params.get("cm_launch")
    if ticket and re.fullmatch(r"[A-Za-z0-9_-]{20,128}", ticket):
        mark = hashlib.sha256(ticket.encode()).hexdigest()
        if mark != state.get("launch"):
            state.clear()
            state.update(ticket=ticket, launch=mark)
    configured = https(setting("SUPABASE_URL")) and bool(
        setting("SUPABASE_SERVICE_ROLE_KEY") or setting("SUPABASE_SECRET_KEY"))
    book_ready = content_key() is not None and (STATIC / BOOK_BIN_NAME).exists()
    if configured and state.get("catalog_checked") != CATALOG_REVISION:
        state["catalog_checked"] = CATALOG_REVISION
        start = perf_counter()
        outcome, fields = "saved", {}
        try:
            publish_catalog(setting("SUPABASE_URL"), CATALOG_REVISION, book_ready)
        except HTTPError as error:
            fields, _ = database_error(error)
            outcome = "retry"
        except (ValueError, OSError, RuntimeError):
            outcome = "retry"
        state["catalog_status"] = dict(operation="catalog", outcome=outcome, code=fields.pop("http_status", None),
                                       ms=round((perf_counter() - start) * 1000), **fields)
    back_col, top_col, _ = st.columns([1.3, 1.3, 5], gap="small")
    with back_col:
        st.link_button("← ちょこまなへ", hub_return_url(), use_container_width=True)
    with top_col:
        if st.button("⌂ トップに戻る", key="history_go_top", use_container_width=True):
            state["go_top"] = state.get("go_top", 0) + 1
    build = hashlib.sha256(PAGE.encode("utf-8")).hexdigest()[:16]
    component = declare_component(f"chokomana_history_{build}", path=frontend_folder(PAGE).name)
    book = None
    if state.get("book_wanted"):
        started = perf_counter()
        book, why = book_or_none()
        state["book_status"] = dict(status="ready" if book else why, ms=round((perf_counter() - started) * 1000))
    speed = st.query_params.get("cm_speech_speed")
    try:
        speed = float(speed) if speed is not None else None
    except ValueError:
        speed = None
    question = st.query_params.get("cm_question")
    message = component(
        data=STATIC_DATA, book=book_payload(book) if book else None, book_status=state.get("book_status"),
        book_ready=book_ready, build=build, go_top=state.get("go_top", 0), configured=configured,
        profile=state.get("profile"), assignment=state.get("assignment"), ack=state.get("ack"),
        cm_tts=cm_tts_config(setting("SUPABASE_URL"), setting("SUPABASE_SERVICE_ROLE_KEY") or setting("SUPABASE_SECRET_KEY")) if configured else None,
        catalog_status=state.get("catalog_status"), speech_speed=speed if speed and 0.5 <= speed <= 1.6 else None,
        open_question=question if isinstance(question, str) and len(question) < 80 else None,
        key="history_" + state.get("launch", "standalone")[:16], default=None)
    if isinstance(message, dict):
        try:
            if process(message, state, configured):
                st.rerun()
        except (ValueError, KeyError, TypeError):
            return


if __name__ == "__main__":
    main()
