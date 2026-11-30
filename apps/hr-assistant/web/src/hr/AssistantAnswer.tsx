import type { ReactNode } from "react";
import { Check, ChevronDown, ChevronRight, Copy } from "lucide-react";
import type { EvidenceSource, HrAnswer } from "./api";
import { CalculationRuleBasis } from "./CalculationRuleBasis";

function paragraphParts(answer: HrAnswer, text: string) {
  const isSummary = answer.answer_method === "VERIFIED_SOURCE_SUMMARY"
    || answer.cache?.origin_method === "VERIFIED_SOURCE_SUMMARY";
  const match = isSummary && /^\*\*([^*\r\n]{1,32})\*\*\r?\n([\s\S]+)$/.exec(text.trim());
  if (match && match[1].trim() && match[2].trim()) {
    return { heading: match[1].trim(), body: match[2].trim() };
  }
  return { heading: null, body: text };
}

export function AnswerParagraph({ answer, text }: { answer: HrAnswer; text: string }) {
  const { heading, body } = paragraphParts(answer, text);
  return (
    <>
      {heading && <h3 className="sa-answer-topic">{heading}</h3>}
      <p>{body}</p>
    </>
  );
}

function answerTexts(answer: HrAnswer) {
  const texts = [
    ...answer.paragraphs.map(paragraph => paragraph.text),
    ...(answer.understanding?.clarification ? [answer.understanding.clarification] : []),
    ...answer.missing_information,
    ...(answer.condition_review_required ?? []),
  ].filter(text => text.trim());
  if (!texts.length) texts.push("답변에 필요한 근거를 더 확인해야 해요.");
  return [...new Set(texts)];
}

function evidenceGroups(answer: HrAnswer) {
  const citations = answer.paragraphs.flatMap(paragraph => paragraph.citations);
  const conditions = answer.source_conditions ?? [];
  const cited = new Set([...citations.map(item => item.source_id), ...conditions.map(item => item.source_id)]);
  return answer.sources
    .filter(source => cited.has(source.id) || !answer.paragraphs.length)
    .map(source => ({
      source,
      quotes: [...new Set([
        ...citations.filter(item => item.source_id === source.id).map(item => item.quote),
        ...conditions.filter(item => item.source_id === source.id).map(item => item.quote),
      ])].filter((quote, index, all) => !all.some((other, otherIndex) => otherIndex !== index && other.includes(quote))),
    }));
}

export function answerForCopy(answer: HrAnswer) {
  const texts = answerTexts(answer).map(text => {
    const { heading, body } = paragraphParts(answer, text);
    return heading ? heading + "\n" + body : body;
  });
  if (answer.answer_method === "LOCAL_RESPONSE") return texts.join("\n\n");
  const reference = answer.calculation_reference;
  const sources = evidenceGroups(answer).map(({source, quotes}) =>
    source.title + " · " + source.section + (quotes.length ? "\n" + quotes.join("\n\n") : ""));
  return [
    ...texts,
    "근거 및 출처",
    ...sources,
    ...(reference?.basis.sources.map(source => source.title + " · " + source.section + "\n" + source.text) ?? []),
    ...(!sources.length && !reference ? ["확인한 문서 출처가 없습니다."] : []),
  ].join("\n\n");
}

export function AssistantAnswer({
  answer,
  onSource,
  onCopy,
  copied,
  onReview,
  feedback,
}: {
  answer: HrAnswer;
  onSource: (source: EvidenceSource) => void;
  onCopy: () => void;
  copied: boolean;
  onReview: (query: string) => void;
  feedback?: ReactNode;
}) {
  const local = answer.answer_method === "LOCAL_RESPONSE";
  const groups = evidenceGroups(answer);
  const reference = answer.answer_method === "VERIFIED_CALCULATION_RULE_REFERENCE"
    ? answer.calculation_reference : undefined;
  const held = answer.validation === "NAMED_SOURCE_HELD_NO_SUBSTITUTE_OR_GENERATION";
  const copyButton = (
    <button type="button" className="sa-answer-copy" onClick={onCopy}
      aria-label={local ? "답변 복사" : "답변과 출처 복사"} title={copied ? "복사됨" : "답변 복사"}>
      {copied ? <Check size={15} /> : <Copy size={15} />}
    </button>
  );
  return (
    <div className={"sa-answer sa-simple-answer" + (local ? " sa-local-answer" : "")}>
      <div className="sa-answer-body" aria-label="답변">
        {answerTexts(answer).map((text, index) => (
          <section className="sa-answer-part" key={index}>
            <AnswerParagraph answer={answer} text={text} />
          </section>
        ))}
      </div>
      {local ? <div className="sa-local-actions">{copyButton}</div> : (
        <details className="sa-answer-evidence">
          <summary>근거 및 출처 <ChevronDown size={16} /></summary>
          <div className="sa-evidence-actions">{copyButton}</div>
          {!!groups.length && <p><strong>규정 원문</strong></p>}
          {groups.map(({source, quotes}, index) => (
            <article className="sa-evidence-source" key={source.id}>
              <button type="button" className="sa-evidence-source-link"
                onClick={() => onSource(source)} title={source.section}>
                <span className="sa-source-number">{index + 1}</span>
                <span><strong>{source.title}</strong><small>{source.section}{source.company === 'USER_UPLOAD' && ` · PDF ${source.page_start}${source.page_end !== source.page_start ? '–'+source.page_end : ''}쪽`}</small></span>
                <ChevronRight size={15} />
              </button>
              {!!quotes.length && (
                <details className="sa-evidence-quotes">
                  <summary>근거 원문 보기</summary>
                  {quotes.map((quote, quoteIndex) => <blockquote key={quoteIndex}>{quote}</blockquote>)}
                </details>
              )}
            </article>
          ))}
          {reference?.topic === "night_allowance"
            ? <CalculationRuleBasis basis={reference.basis} compact title="야간근무수당 원문" />
            : reference && <CalculationRuleBasis basis={reference.basis} referenceOnly />}
          {!groups.length && !reference && <p className="sa-no-document-source">확인한 문서 출처가 없습니다.</p>}
          {held && (
            <button type="button" className="sa-find-held-source"
              onClick={() => onReview(answer.held_documents?.[0] ?? "")}>관련 원문 찾아보기<ChevronRight size={14} /></button>
          )}
          {feedback && <div className="sa-source-feedback">{feedback}</div>}
        </details>
      )}
    </div>
  );
}
