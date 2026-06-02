const { NtlmClient } = require('axios-ntlm');

const TFS_URL = process.argv[2] || 'http://192.168.40.200:8080';
const COLLECTION = process.argv[3] || 'OpenSDK';
const PROJECT = process.argv[4];
const USERNAME = process.argv[5];
const PASSWORD = process.argv[6];
const BUILD_ID = process.argv[7];

if (!PROJECT || !USERNAME || !PASSWORD || !BUILD_ID) {
  console.log('用法: node tfs-artifacts.js <TFS_URL> <COLLECTION> <PROJECT> <USERNAME> <PASSWORD> <BUILD_ID>');
  console.log('示例: node tfs-artifacts.js http://192.168.40.200:8080 OpenSDK AppCCGR $TFS_USER $TFS_PASSWORD 56437');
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

function unique(values) {
  return [...new Set(values.filter(Boolean))];
}

function extractApkUrls(text) {
  const urls = [];
  const patterns = [
    /Deploying artifact:\s*(https?:\/\/[^\s"']+\.apk)/gi,
    /(https?:\/\/[^\s"']+\.apk)/gi,
  ];

  for (const pattern of patterns) {
    let match;
    while ((match = pattern.exec(text)) !== null) {
      urls.push(match[1]);
    }
  }

  return unique(urls);
}

async function tryGet(url) {
  try {
    return await ntlmClient.get(url);
  } catch (e) {
    return null;
  }
}

async function getBuildInfo() {
  const urls = apiVersions.flatMap(apiVersion => [
    `${TFS_URL}/tfs/${COLLECTION}/${PROJECT}/_apis/build/builds/${BUILD_ID}?api-version=${apiVersion}`,
    `${TFS_URL}/tfs/DefaultCollection/${PROJECT}/_apis/build/builds/${BUILD_ID}?api-version=${apiVersion}`,
  ]);

  for (const url of urls) {
    const response = await tryGet(url);
    if (response?.data) return response.data;
  }
  return null;
}

async function getStandardArtifacts() {
  const urls = apiVersions.flatMap(apiVersion => [
    `${TFS_URL}/tfs/${COLLECTION}/${PROJECT}/_apis/build/builds/${BUILD_ID}/artifacts?api-version=${apiVersion}`,
    `${TFS_URL}/tfs/DefaultCollection/${PROJECT}/_apis/build/builds/${BUILD_ID}/artifacts?api-version=${apiVersion}`,
  ]);

  for (const url of urls) {
    const response = await tryGet(url);
    const values = response?.data?.value;
    if (Array.isArray(values)) {
      return values.map(item => ({
        name: item.name || '',
        url: item.resource?.downloadUrl || item.resource?.url || '',
      }));
    }
  }
  return [];
}

async function getTimelineRecords() {
  const urls = apiVersions.flatMap(apiVersion => [
    `${TFS_URL}/tfs/${COLLECTION}/${PROJECT}/_apis/build/builds/${BUILD_ID}/timeline?api-version=${apiVersion}`,
    `${TFS_URL}/tfs/DefaultCollection/${PROJECT}/_apis/build/builds/${BUILD_ID}/timeline?api-version=${apiVersion}`,
  ]);

  for (const url of urls) {
    const response = await tryGet(url);
    const records = response?.data?.records;
    if (Array.isArray(records)) return records;
  }
  return [];
}

async function getLogText(logId) {
  const urls = apiVersions.flatMap(apiVersion => [
    `${TFS_URL}/tfs/${COLLECTION}/${PROJECT}/_apis/build/builds/${BUILD_ID}/logs/${logId}?api-version=${apiVersion}`,
    `${TFS_URL}/tfs/DefaultCollection/${PROJECT}/_apis/build/builds/${BUILD_ID}/logs/${logId}?api-version=${apiVersion}`,
  ]);

  for (const url of urls) {
    const response = await tryGet(url);
    if (response?.data !== undefined) {
      return typeof response.data === 'string' ? response.data : JSON.stringify(response.data);
    }
  }
  return '';
}

async function main() {
  const build = await getBuildInfo();
  if (build) {
    console.log(`BUILD_ID:${build.id || BUILD_ID}`);
    console.log(`BUILD_NUMBER:${build.buildNumber || ''}`);
    console.log(`STATUS:${build.status || ''}`);
    console.log(`RESULT:${build.result || 'none'}`);
    console.log(`BRANCH:${build.sourceBranch || ''}`);
  } else {
    console.log(`BUILD_ID:${BUILD_ID}`);
    console.log('BUILD_INFO:未获取到');
  }

  const artifacts = await getStandardArtifacts();
  if (artifacts.length > 0) {
    console.log('ARTIFACT_SOURCE:tfs-artifacts-api');
    for (const artifact of artifacts) {
      console.log(`ARTIFACT:${artifact.name}|${artifact.url}`);
    }

    const artifactApkUrls = unique(artifacts.flatMap(item => extractApkUrls(item.url)));
    for (const url of artifactApkUrls) {
      console.log(`APK_URL:${url}`);
    }
    return;
  }

  console.log('ARTIFACT_SOURCE:tfs-artifacts-api-empty');
  console.log('INFO:标准 TFS artifacts 为空，开始从 timeline/logs 解析 APK URL');

  const records = await getTimelineRecords();
  const logIds = unique(records.map(record => record.log?.id).map(String));
  console.log(`LOG_COUNT:${logIds.length}`);

  const apkUrls = [];
  for (const logId of logIds) {
    const text = await getLogText(logId);
    const urls = extractApkUrls(text);
    if (urls.length > 0) {
      console.log(`LOG_MATCH:${logId}:${urls.length}`);
      apkUrls.push(...urls);
    }
  }

  const finalUrls = unique(apkUrls);
  if (finalUrls.length === 0) {
    console.log('APK_URL:未找到');
    process.exitCode = 2;
    return;
  }

  console.log('ARTIFACT_SOURCE:tfs-build-logs');
  for (const url of finalUrls) {
    console.log(`APK_URL:${url}`);
  }
}

main().catch(e => {
  console.error('查询产物失败:', e.response?.status || e.message);
  process.exit(1);
});
