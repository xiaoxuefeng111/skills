const JENKINS_URL = process.argv[2] || 'http://192.168.30.28:8080';
const JOB_NAME = process.argv[3] || 'QS_Android';
const BUILD_NUMBER = process.argv[4];
const MAX_LINES = parseInt(process.argv[5] || '120', 10);

if (!BUILD_NUMBER) {
  console.log('用法: node jenkins-log-summary.js <JENKINS_URL> <JOB_NAME> <BUILD_NUMBER> [MAX_LINES]');
  console.log('示例: node jenkins-log-summary.js http://192.168.30.28:8080 QS_Android 767 120');
  process.exit(1);
}

const keywordPattern = /error|exception|failure|failed|fatal|could not|cannot|unable|BUILD FAILED|构建失败|失败|异常|错误/i;
const urlPattern = /https?:\/\/[^\s"']+\.(?:aar|apk)/gi;

function unique(values) {
  return [...new Set(values.filter(Boolean))];
}

function linesOf(text) {
  return String(text || '').split(/\r?\n/);
}

function findKeywordLines(lines, context = 2) {
  const indexes = [];
  lines.forEach((line, index) => {
    if (keywordPattern.test(line)) indexes.push(index);
  });

  const selected = new Set();
  for (const index of indexes) {
    const start = Math.max(0, index - context);
    const end = Math.min(lines.length - 1, index + context);
    for (let i = start; i <= end; i++) selected.add(i);
  }

  return [...selected].sort((a, b) => a - b).map(index => `${index + 1}: ${lines[index]}`);
}

async function main() {
  const base = JENKINS_URL.replace(/\/$/, '');
  const encodedJob = JOB_NAME.split('/').map(encodeURIComponent).join('/job/');
  const buildUrl = `${base}/job/${encodedJob}/${BUILD_NUMBER}/`;
  const apiUrl = `${buildUrl}api/json`;
  const consoleUrl = `${buildUrl}consoleText`;

  console.log(`JENKINS_BUILD_URL:${buildUrl}`);

  let status = {};
  try {
    const response = await fetch(apiUrl);
    if (response.ok) status = await response.json();
  } catch (_) {
    // ignore, consoleText may still be available
  }

  if (Object.keys(status).length > 0) {
    console.log(`BUILD_NUMBER:${status.number || BUILD_NUMBER}`);
    console.log(`BUILDING:${status.building}`);
    console.log(`RESULT:${status.result || 'none'}`);
    console.log(`DURATION_MS:${status.duration || 0}`);
  }

  const response = await fetch(consoleUrl);
  if (!response.ok) {
    console.log(`ERROR:无法读取 Jenkins 日志，HTTP ${response.status}`);
    process.exit(1);
  }

  const text = await response.text();
  const lines = linesOf(text);
  const artifactUrls = unique(text.match(urlPattern) || []);
  const errorLines = findKeywordLines(lines);
  const tail = lines.slice(Math.max(0, lines.length - MAX_LINES));

  console.log(`LOG_LINES:${lines.length}`);

  if (artifactUrls.length > 0) {
    for (const url of artifactUrls) {
      if (/\.aar$/i.test(url)) console.log(`AAR_URL:${url}`);
      if (/\.apk$/i.test(url)) console.log(`APK_URL:${url}`);
    }
  }

  const shouldShowErrorContext = !status.result || status.result !== 'SUCCESS';
  if (shouldShowErrorContext && errorLines.length > 0) {
    console.log('---ERROR_CONTEXT_BEGIN---');
    console.log(errorLines.slice(-MAX_LINES).join('\n'));
    console.log('---ERROR_CONTEXT_END---');
  } else if (shouldShowErrorContext) {
    console.log('ERROR_CONTEXT:未发现明显错误关键词');
  } else {
    console.log('ERROR_CONTEXT:构建成功，已跳过错误关键词摘要');
  }

  console.log('---LOG_TAIL_BEGIN---');
  console.log(tail.join('\n'));
  console.log('---LOG_TAIL_END---');
}

main().catch(e => {
  console.error('Jenkins 日志摘要失败:', e.message);
  process.exit(1);
});
