const { NtlmClient } = require('axios-ntlm');

const TFS_URL = process.argv[2] || 'http://192.168.40.200:8080';
const COLLECTION = process.argv[3] || 'OpenSDK';
const PROJECT = process.argv[4];
const USERNAME = process.argv[5];
const PASSWORD = process.argv[6];
const BUILD_ID = process.argv[7];
const MAX_LINES = parseInt(process.argv[8] || '120', 10);

if (!PROJECT || !USERNAME || !PASSWORD || !BUILD_ID) {
  console.log('用法: node tfs-log-summary.js <TFS_URL> <COLLECTION> <PROJECT> <USERNAME> <PASSWORD> <BUILD_ID> [MAX_LINES]');
  console.log('示例: node tfs-log-summary.js http://192.168.40.200:8080 OpenSDK AppCCGR $TFS_USER $TFS_PASSWORD 56437 120');
  process.exit(1);
}

let domain = '';
let username = USERNAME;
if (USERNAME.includes('\\')) {
  const parts = USERNAME.split('\\');
  domain = parts[0];
  username = parts[1];
}

const ntlmClient = NtlmClient({ username, password: PASSWORD, domain, workstation: '' });
const apiVersions = ['2.0', '4.1', '5.0'];
const keywordPattern = /error|exception|failure|failed|fatal|could not|cannot|unable|BUILD FAILED|构建失败|失败|异常|错误/i;
const urlPattern = /https?:\/\/[^\s"']+\.(?:aar|apk)/gi;

function unique(values) {
  return [...new Set(values.filter(Boolean))];
}

function linesOf(text) {
  return String(text || '').split(/\r?\n/);
}

function normalizeLogData(data) {
  if (typeof data === 'string') return data;
  if (Array.isArray(data?.value)) return data.value.join('\n');
  return JSON.stringify(data || '');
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

async function tryGet(url) {
  try {
    return await ntlmClient.get(url);
  } catch (_) {
    return null;
  }
}

function buildUrls(path) {
  return apiVersions.flatMap(apiVersion => [
    `${TFS_URL}/tfs/${COLLECTION}/${PROJECT}/_apis/build/builds/${BUILD_ID}${path}?api-version=${apiVersion}`,
    `${TFS_URL}/tfs/DefaultCollection/${PROJECT}/_apis/build/builds/${BUILD_ID}${path}?api-version=${apiVersion}`,
  ]);
}

async function getFirst(path, predicate = data => data) {
  for (const url of buildUrls(path)) {
    const response = await tryGet(url);
    if (response?.data !== undefined && predicate(response.data)) return response.data;
  }
  return null;
}

async function main() {
  const build = await getFirst('', data => data && typeof data === 'object');
  if (build) {
    console.log(`BUILD_ID:${build.id || BUILD_ID}`);
    console.log(`BUILD_NUMBER:${build.buildNumber || ''}`);
    console.log(`STATUS:${build.status || ''}`);
    console.log(`RESULT:${build.result || 'none'}`);
    console.log(`BRANCH:${build.sourceBranch || ''}`);
    console.log(`QUEUE_TIME:${build.queueTime || ''}`);
    console.log(`START_TIME:${build.startTime || ''}`);
    console.log(`FINISH_TIME:${build.finishTime || ''}`);
    console.log(`URL:${build.url || ''}`);
  } else {
    console.log(`BUILD_ID:${BUILD_ID}`);
    console.log('BUILD_INFO:未获取到');
  }

  const timeline = await getFirst('/timeline', data => Array.isArray(data?.records));
  const records = Array.isArray(timeline?.records) ? timeline.records : [];
  console.log(`TIMELINE_RECORDS:${records.length}`);

  for (const record of records) {
    const logId = record.log?.id || '';
    if (logId) {
      console.log(`TASK:${record.name || ''}|state=${record.state || ''}|result=${record.result || ''}|log=${logId}`);
    }
  }

  const logIds = unique(records.map(record => record.log?.id).map(id => id && String(id)));
  const allArtifactUrls = [];
  const allErrorLines = [];
  const tails = [];

  for (const logId of logIds) {
    const raw = await getFirst(`/logs/${logId}`, data => data !== undefined);
    if (raw === null) continue;

    const text = normalizeLogData(raw);
    const lines = linesOf(text);
    const urls = unique(text.match(urlPattern) || []);
    const errors = findKeywordLines(lines);

    allArtifactUrls.push(...urls);
    if (errors.length > 0) {
      allErrorLines.push(`### LOG ${logId}`);
      allErrorLines.push(...errors.slice(-MAX_LINES));
    }

    tails.push(`### LOG ${logId}`);
    tails.push(...lines.slice(Math.max(0, lines.length - Math.min(MAX_LINES, 40))));
  }

  for (const url of unique(allArtifactUrls)) {
    if (/\.aar$/i.test(url)) console.log(`AAR_URL:${url}`);
    if (/\.apk$/i.test(url)) console.log(`APK_URL:${url}`);
  }

  const shouldShowErrorContext = !build || build.status !== 'completed' || build.result !== 'succeeded';
  if (shouldShowErrorContext && allErrorLines.length > 0) {
    console.log('---ERROR_CONTEXT_BEGIN---');
    console.log(allErrorLines.slice(-MAX_LINES).join('\n'));
    console.log('---ERROR_CONTEXT_END---');
  } else if (shouldShowErrorContext) {
    console.log('ERROR_CONTEXT:未发现明显错误关键词');
  } else {
    console.log('ERROR_CONTEXT:构建成功，已跳过错误关键词摘要');
  }

  console.log('---LOG_TAIL_BEGIN---');
  console.log(tails.slice(-MAX_LINES).join('\n'));
  console.log('---LOG_TAIL_END---');
}

main().catch(e => {
  console.error('TFS 日志摘要失败:', e.response?.status || e.message);
  process.exit(1);
});
