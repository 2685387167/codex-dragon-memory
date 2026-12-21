"""本机对话召回。分别匹配原句、完整主题和相邻字组，不改写保存的记忆。"""

import math
import re
import unicodedata
from collections import Counter


HAN = r'[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af]'
HAN_CHAR = re.compile(HAN)
# 技术名称保留内部连接符，中文与英文相连时仍可分别查找。
TOKENS = re.compile(rf'{HAN}+|[a-z0-9_]+(?:[./-][a-z0-9_]+)*(?:\+\+|#)?|[^\W\d_]+')
TIME_SCOPE = re.compile(r'(?:上上|下下|上|(?<!一)下|这|那|本|每)个?(?:星期|周|月|季度)')
GENERAL_TERMS = re.compile(
    r'项目|工作|任务|本轮|每轮|当前|相关|这些|哪些|如何|需要|约定|问题|一个|处理|一下'
    r'|为什么|什么|怎么样?|多少(?:钱)?|能不能|可不可以|有没有|是否|怎样|哪种'
    r'|怎么|帮忙|帮我|给我|我们|现在|事情|关于|麻烦|请问|可以|使用|一下子|一点|一下儿')
# 单独查询时这些名词有含义，附在具体主题旁时不应单独带回其他条目。
CONTEXT_NOUNS = {'资料', '内容', '信息', '说明', '情况', '相关', '方式', '方法', '一起', '一同', '共同'}
# 请求成分只在边界处剥离。保留剥离前的完整词组，避免切坏含动词的名称。
ACTION = (r'撰写|编写|生成|制作|整理|起草|准备|总结|修改|润色|查看|查询|查找|检查|看看'
          r'|联系|介绍|优化|重写|翻译|补充|询问|咨询|请教|联络|通知|寻找|搜索|检索|回忆'
          r'|确认|核对|了解|打听|沟通|协助|写|做|查|看|改|问|找|搜|叫|喊')
HELP = r'请你|请您|麻烦你?|帮我们|帮我|帮忙|给我|替我|帮咱们|帮咱|协助'
POLITE = r'请问|请|能否|能不能|可以|可否|[你您]?(?:能|去|先|知道)|我想知道|我想要?|我需要|想要?|希望|再|来|一下|试着|如何|怎么'
ROLE = r'让|把|将|向|跟|和|找|请|由|叫|问|托|给'
# 未带数字时，量词后至少还需一个完整主题，避免把“条码”“条款”拆成单字。
QUANTITY = r'一[份个篇条张封本位项]|[份个篇条张封](?=.[^吗呢吧呀啊哦啦了])'
# 后续动作不参与普通词尾剥离，保留“数据分析”等原词。
DISCUSS = r'商量|讨论|协商'
FOLLOW = rf'{DISCUSS}|排查|分析|复核|处理'
REQUEST = re.compile(rf'{HELP}|(?P<verb>{ACTION})(?:一(?P=verb)|[下好])?|{POLITE}|{ROLE}|{QUANTITY}')
END_REQUEST = re.compile(rf'(?:(?:{ACTION})[下好]?|{HELP}|一下|一点|是谁|怎么写|模板|格式|范文|写法|帮个忙|呢|吧|吗|呀|啊|哦|啦|了)$')
CUE = re.compile(rf'(?:你|您)?(?:也|都)?(?:{HELP}|请(?={HELP}|{ACTION}|把|让)|能不能|可不可以|能否)')
ADDRESS = re.compile(rf'(?:{HAN}{{1,8}}|[a-z][a-z0-9_-]{{0,24}})')
# “一起”后面有动作时才断开，避免把“一起事故”“共同体”拆开。
TOGETHER = rf'(?:(?:也|都)?(?:一起|一同|共同)|也|都)(?:{FOLLOW}|(?={HELP}|{ACTION}|能|可以|要|想))'
SPLIT = re.compile(rf'{HELP}|{TOGETHER}|以及|还有|或者|并且|顺便|然后|发给|交给|有关|关于'
                   rf'|(?:应该|该|要)?怎么|(?:{ACTION}|{FOLLOW})一下|[的和与给及、]')
INNER_ACTION = re.compile(rf'(?<={HAN}{{2}})(?:(?:{ACTION}|{FOLLOW})(?={HAN}{{2}})|(?:{DISCUSS})$)')
AFTER_IDENTIFIER = re.compile(rf'(?<=[a-z0-9])(?:{FOLLOW})(?={HAN}{{2}})')
DIRECTED = re.compile(r'(?:请|找|让|叫|喊|问|联系|联络|通知|向|托|给)$')
DEMAND = re.compile(rf'(?:我们?)?(?:需要|寻求|请求|想要)\s*({ACTION}|{FOLLOW})[吗呢吧]?[。!?]?')
# 对照词库标出可能的词界。既能识别夹在长句中的名称，也不要求名称本身符合请求语法。
BOUNDARY = re.compile(rf'(?=({SPLIT.pattern}|{REQUEST.pattern}|{GENERAL_TERMS.pattern}'
                      rf'|(?P<repeat>{HAN})一?(?P=repeat)|[之以][前后]|有无|知道|记得|提到|提过'
                      r'|[帮吗吧呢呀啊了是要来在用能和跟说做去时该拿过我你他她]|[^\w]))')
LANGUAGE_WORD = re.compile(r'语言|语种|中文|汉语|英语|英文|日语|日文|法语|德语|韩语')
REPLY_CONTEXT = re.compile(r'回复|回答|答复|交流|沟通|对话|聊天|界面|默认|偏好|说中文')
LANGUAGE_QUESTION = re.compile(r'(?:什么|哪一?[门种])(?:编程|开发)?(?:语言|语种)')
TECHNICAL_LANGUAGE = re.compile(r'编程语言|开发语言|语言(?:开发|编程|实现|编写|写程序|写代码)')
END_OF_WORK = re.compile(
    r'收尾|收工|交付前|交付时|准备交付|即将交付|(?:工作|任务|本轮|每轮|项目)(?:即将)?(?:完成|结束)(?!率|度|量|数)'
    r'|\b(?:wrap[ -]?up|before handoff)\b', re.I)


def normalize(text):
    """统一全半角和大小写。仅在检索过程中使用。"""
    return unicodedata.normalize('NFKC', text).casefold().strip()


def separate_time_scope(text):
    """查询和候选都按时间词断开，防止跨词拼出另一主题。"""
    return TIME_SCOPE.sub(r'\g<0> ', text)


def trim_request(text):
    """从两端逐个剥离请求成分，兼容重复动词、助词、数量词和倒装。"""
    start, end = 0, len(text)
    while match := REQUEST.match(text, start, end):
        start = match.end()
    while match := END_REQUEST.search(text, max(start, end - 8), end):
        end = match.start()
    return text[start:end]


def request_subject(query):
    """区分开场称呼、被请求的对象和倒装主题。只有后面确有新主题才忽略称呼。"""
    cue = CUE.search(query)
    if cue:
        before = query[:cue.start()].strip(' ,:、')
        after = query[cue.end():].strip()
        if not trim_request(re.sub(r'[\s,。!?]+', '', after)):
            # 倒装请求的宾语在前面。单独的“某人，请帮忙”也保留对象。
            parts = re.split(r'[,:]\s*', before, maxsplit=1)
            if len(parts) == 2 and ADDRESS.fullmatch(parts[0]) and trim_request(parts[1]):
                return parts[1]
            return before or query
        if ADDRESS.fullmatch(before) and not REQUEST.match(before):
            return after
    # 有标点或空格的直接称呼也适用于没有“帮我”的请求。
    parts = re.split(r'[,: ]\s*', query, maxsplit=1)
    if (len(parts) == 2 and ADDRESS.fullmatch(parts[0]) and not REQUEST.match(parts[0])
            and REQUEST.match(parts[1])
            and trim_request(parts[1])):
        return parts[1]
    return query


def language_subject(query):
    """将回复语言约定与询问某个对象的语言分开，保留识别问题中的对象。"""
    if not LANGUAGE_WORD.search(query):
        return query, False
    question = LANGUAGE_QUESTION.search(query)
    conversational = bool(REPLY_CONTEXT.search(query)) and not TECHNICAL_LANGUAGE.search(query)
    if question:
        prefix = query[:question.start()].rstrip()
        identifies = prefix.endswith(('是', '属于')) and not re.search(r'默认|回复|交流|聊天|对话', prefix)
        if identifies or not conversational:
            topic = LANGUAGE_QUESTION.sub(' ', query)
            return re.sub(r'请回答|请问|告诉我|默认', ' ', topic), False
    return query, conversational


def query_terms(subject):
    """提取完整主题及辅助字组。请求语、连接词、标点和不同文字系统之间不拼字组。"""
    topics, pairs = set(), set()
    # 中英混排时先识别紧跟设备或工具名的动作，再按文字种类拆词。
    for token in TOKENS.findall(AFTER_IDENTIFIER.sub(' ', subject)):
        if not HAN_CHAR.match(token):
            topics.add(token)
            continue
        for section in SPLIT.split(token):
            # “查下周报”也可理解为“查一下周报”。保留这一整词解释，但字组只从
            # 先切时间的路径产生，避免“查下周报到事项”靠跨界残片入选。
            parts = TIME_SCOPE.split(section)
            if len(parts) > 1:
                alternative = trim_request(section)
                if len(alternative) >= 2 and not TIME_SCOPE.search(alternative):
                    topics.add(alternative)
            for chunk in parts:
                part = trim_request(chunk)
                if not GENERAL_TERMS.sub('', part):
                    continue
                if len(part) >= 2:
                    topics.add(part)
                # “请财务核对预算”保留完整短语，也匹配“财务”和“预算”。只拆已识别的请求。
                if len(part) >= 4 and DIRECTED.search(chunk, 0, chunk.find(part)):
                    topics.update(piece for piece in INNER_ACTION.split(part)
                                  if len(piece) >= 2 and not GENERAL_TERMS.fullmatch(piece))
                for word in GENERAL_TERMS.split(part):
                    if len(word) > 1:
                        pairs.update(word[i:i+2] for i in range(len(word)-1))
    if topics - CONTEXT_NOUNS or '的' in subject:
        topics.difference_update(CONTEXT_NOUNS)
        pairs.difference_update(CONTEXT_NOUNS)
    return topics, pairs


def contains(text, term):
    """技术名按完整词查，避免短英文缩写命中另一个标识符内部。"""
    if term not in text:
        return False
    left = r'(?<![a-z0-9_])' if term[0].isascii() else ''
    right = r'(?![a-z0-9_+#])' if term[-1].isascii() else ''
    return not (left or right) or bool(re.search(left + re.escape(term) + right, text))


def name_matcher(subject):
    """以标题和完整标签为动态词表，短词两侧都需有边界，复合词可以包含连接词。"""
    text = TIME_SCOPE.sub(' ', subject)
    boundaries = {0, len(text)}
    grammar = set()
    requests = set()
    for match in BOUNDARY.finditer(text):
        left, right = match.span(1)
        boundaries.update((left, right))
        grammar.update(range(left, right))
        if REQUEST.fullmatch(match[1]):
            requests.add(right)

    def matches(term):
        if (not term or term not in text or term in CONTEXT_NOUNS
                or REQUEST.fullmatch(term) or not GENERAL_TERMS.sub('', term)):
            return False
        if not HAN_CHAR.match(term) or term[-1].isascii():
            return contains(text, term)
        if len(term) >= 3:
            return True
        start = text.find(term)
        while start >= 0:
            if start + len(term) in boundaries:
                if start in boundaries and (len(term) > 1 or start not in grammar):
                    return True
                # “请 + 未知动词 + 名称”允许词库补充分词。右侧仍须有边界。
                complement = start > 0 and text[start - 1] == '到'
                verb = start - 2 in requests and all(HAN_CHAR.match(c) for c in text[start - 2:start])
                if len(term) > 1 and (complement or verb):
                    return True
            start = text.find(term, start + 1)
        return False

    return matches


def body_matches(body, term):
    """正文里的短中文词需要独立出现。长词和技术名沿用完整匹配。"""
    if not contains(body, term):
        return False
    if len(term) > 2 or not HAN_CHAR.match(term):
        return True
    return bool(re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', body))


def rank_for_recall(rows, query):
    """按原句、完整主题、字段及字组覆盖率排序。同分沿用原有顺序。"""
    query = normalize(query)
    if not query:
        return rows
    exact_terms = [separate_time_scope(term) for term in query.split()]
    subject, reply_language = language_subject(query)
    subject = request_subject(subject)
    topics, pairs = query_terms(subject)
    # “需要某项操作”中动作本身就是查询目标。后面有宾语时仍按普通请求处理。
    demand = DEMAND.fullmatch(query)
    if demand and len(demand[1]) >= 2:
        topics.add(demand[1])
        # 请求语被当作名词单独询问时，等同于直接查这个词，保留正文中的原词匹配。
        if re.fullmatch(HELP, demand[1]):
            exact_terms = [demand[1]]
    # 原始标题和标签也是当前库的词汇。不受语气词剥离影响，尤其适合复合名和混排名称。
    named = name_matcher(subject)
    closing = bool(END_OF_WORK.search(query))
    candidates = []
    frequency = Counter()
    for row in rows:
        title = separate_time_scope(normalize(row['title']))
        labels = [separate_time_scope(tag.strip()) for tag in re.split(r'[,、]', normalize(row['tags'])) if tag.strip()]
        heading = title + ' ' + ' '.join(labels)
        body = separate_time_scope(normalize(row['body']))
        content = heading + ' ' + body
        exact = all(contains(content, term) for term in exact_terms)
        stage = closing and bool(END_OF_WORK.search(content))
        language = bool(reply_language and LANGUAGE_WORD.search(heading) and REPLY_CONTEXT.search(heading)
                        and not TECHNICAL_LANGUAGE.search(heading))
        full = {term for term in (title, *labels) if term in topics or named(term)}
        head = {term for term in topics if len(term) >= 2 and contains(heading, term)}
        literal = {term for term in topics - head if len(term) >= 2 and body_matches(body, term)}
        overlap = {pair for pair in pairs if pair in content}
        # 完整主题可独立入选。只有零散字组时仍需两个不同字组。
        strong = full | head | literal
        frequency.update(strong | overlap)
        if exact or stage or language or strong or len(overlap) >= 2:
            title_hits = sum(contains(title, term) for term in strong)
            fields = len(full), title_hits, len(head)
            candidates.append((row, (exact, stage, language), fields, strong, overlap, heading))

    # 只对本次查询命中的词统计文档频率。罕见主题权重更高，正文重复同一个词不叠加。
    weights = {t: math.log((len(rows) + 1) / (df + 0.5)) for t, df in frequency.items()}

    def score(item):
        _, priority, fields, strong, overlap, heading = item
        weight = math.fsum(weights[t] for t in strong)
        support = math.fsum(weights[t] * (2 if t in heading else 1) for t in overlap)
        return priority, bool(strong), weight, fields, support

    candidates.sort(key=score, reverse=True)
    return [entry[0] for entry in candidates]
