/** Heading-aware Markdown chunker for semantic retrieval. */

export interface TextChunk {
  chunkId: string;
  filePath: string;
  heading: string;
  lineStart: number;
  text: string;
}

const HEADING_RE = /^(#{1,6})\s+(.*)$/;

function stripFrontmatter(markdown: string): { body: string; lineOffset: number } {
  const match = markdown.match(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/);
  if (!match) {
    return { body: markdown, lineOffset: 0 };
  }
  const offset = match[0].split(/\r?\n/).length - 1;
  return { body: markdown.slice(match[0].length), lineOffset: offset };
}

export function chunkMarkdown(
  filePath: string,
  markdown: string,
  maxChunkChars = 900,
  minChunkChars = 60
): TextChunk[] {
  const { body, lineOffset } = stripFrontmatter(markdown);
  const lines = body.split(/\r?\n/);

  interface Section {
    heading: string;
    lineStart: number;
    lines: string[];
  }

  const sections: Section[] = [];
  let current: Section = { heading: "", lineStart: lineOffset, lines: [] };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const hMatch = line.match(HEADING_RE);
    if (hMatch) {
      if (current.lines.some((l) => l.trim().length > 0)) {
        sections.push(current);
      }
      current = {
        heading: hMatch[2].trim(),
        lineStart: lineOffset + i,
        lines: [line],
      };
    } else {
      current.lines.push(line);
    }
  }
  if (current.lines.some((l) => l.trim().length > 0)) {
    sections.push(current);
  }

  const chunks: TextChunk[] = [];
  let chunkIdx = 0;

  for (const sec of sections) {
    const rawText = sec.lines.join("\n").trim();
    if (!rawText) continue;

    if (rawText.length <= maxChunkChars) {
      chunks.push({
        chunkId: `${filePath}#${chunkIdx++}`,
        filePath,
        heading: sec.heading,
        lineStart: sec.lineStart,
        text: rawText,
      });
      continue;
    }

    // Split long sections along blank-line paragraphs
    const paragraphs = rawText.split(/\n{2,}/);
    let buffer = "";
    let bufLineStart = sec.lineStart;
    let consumedLines = 0;

    for (const para of paragraphs) {
      const pTrim = para.trim();
      if (!pTrim) continue;
      if (buffer && buffer.length + pTrim.length + 2 > maxChunkChars) {
        chunks.push({
          chunkId: `${filePath}#${chunkIdx++}`,
          filePath,
          heading: sec.heading,
          lineStart: bufLineStart,
          text: buffer.trim(),
        });
        buffer = pTrim;
        bufLineStart = sec.lineStart + consumedLines;
      } else {
        buffer = buffer ? `${buffer}\n\n${pTrim}` : pTrim;
      }
      consumedLines += para.split(/\r?\n/).length + 1;
    }

    if (buffer.trim().length >= minChunkChars || chunks.length === 0) {
      chunks.push({
        chunkId: `${filePath}#${chunkIdx++}`,
        filePath,
        heading: sec.heading,
        lineStart: bufLineStart,
        text: buffer.trim(),
      });
    } else if (chunks.length > 0 && chunks[chunks.length - 1].filePath === filePath) {
      chunks[chunks.length - 1].text += `\n\n${buffer.trim()}`;
    }
  }

  return chunks;
}
