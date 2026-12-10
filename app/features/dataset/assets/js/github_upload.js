export function initializeGithubUpload() {
    const uploadBtn = document.getElementById('github_upload_btn');
    if (!uploadBtn) return;

    uploadBtn.addEventListener('click', handleGithubUpload);
}

function parseGithubInput(rawUrl, rawBranch, rawPath) {
    let cleanUrl = (rawUrl || '').trim().replace(/\/+$/, '').replace(/\.git$/i, '');
    let cleanBranch = (rawBranch || '').trim() || 'main';
    let cleanFolder = (rawPath || '').trim().replace(/^\/+|\/+$/g, '');

    const treeMatch = cleanUrl.match(/^(?:https?:\/\/)?github\.com\/([^/]+\/[^/]+)\/tree\/([^/]+)(?:\/(.*))?$/i);
    if (treeMatch) {
        cleanUrl = `https://github.com/${treeMatch[1]}`;
        if (!rawBranch || rawBranch.trim() === 'main') {
            cleanBranch = treeMatch[2];
        }
        if (!cleanFolder && treeMatch[3]) {
            cleanFolder = treeMatch[3].replace(/^\/+|\/+$/g, '');
        }
    }

    return {
        githubUrl: cleanUrl,
        branch: cleanBranch,
        folder: cleanFolder || null,
    };
}

async function handleGithubUpload(e) {
    e.preventDefault();
    e.stopImmediatePropagation();

    const rawRepoUrl = document.getElementById('github_repo_url')?.value.trim();
    const rawBranch = document.getElementById('github_branch')?.value.trim();
    const rawPath = document.getElementById('github_path')?.value.trim();
    const statusDiv = document.getElementById('github_upload_status');
    const breakdownDiv = document.getElementById('github_import_breakdown');
    const uploadBtn = document.getElementById('github_upload_btn');

    if (statusDiv) {
        statusDiv.innerHTML = '';
        statusDiv.className = 'mt-3 fs-7';
    }
    if (breakdownDiv) {
        breakdownDiv.innerHTML = '';
    }

    if (!rawRepoUrl) {
        showStatus(statusDiv, 'Repository URL is required.', 'error');
        return;
    }

    const { githubUrl, branch, folder } = parseGithubInput(rawRepoUrl, rawBranch, rawPath);
    const zoneEl = document.getElementById('uvl_dropzone') || document.querySelector('[data-dataset-kind]');
    const datasetKind = zoneEl?.dataset.datasetKind || 'uvl';

    uploadBtn.disabled = true;
    const originalText = uploadBtn.innerHTML;
    uploadBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Importing from GitHub...';
    showStatus(statusDiv, 'Downloading and validating repository archive from GitHub...', 'info');

    try {
        const response = await fetch('/hubfile/import-github', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-Requested-With': 'XMLHttpRequest',
            },
            body: JSON.stringify({
                github_url: githubUrl,
                branch: branch,
                folder: folder,
                dataset_kind: datasetKind,
            }),
        });

        let data;
        try {
            data = await response.json();
        } catch (err) {
            showStatus(statusDiv, `Server error: Invalid response (Status ${response.status})`, 'error');
            return;
        }

        if (!response.ok) {
            showStatus(statusDiv, data.message || 'Failed to import from GitHub.', 'error');
            return;
        }

        const imported = Array.isArray(data.imported) ? data.imported : [];
        const rejected = Array.isArray(data.rejected) ? data.rejected : [];
        const skipped = Array.isArray(data.skipped) ? data.skipped : [];

        imported.forEach((item) => {
            if (item.stored_filename) {
                addFileToDropzone(item.stored_filename, item.relative_path || item.original_path || item.stored_filename);
            }
        });

        renderGithubBreakdown(breakdownDiv, imported, rejected, skipped);

        if (imported.length > 0) {
            showStatus(
                statusDiv,
                `Imported ${imported.length} valid file(s) from GitHub${rejected.length > 0 ? ` (${rejected.length} rejected)` : ''}.`,
                rejected.length > 0 ? 'warning' : 'success'
            );
            document.getElementById('github_repo_url').value = '';
            document.getElementById('github_branch').value = 'main';
            document.getElementById('github_path').value = '';
        } else {
            showStatus(
                statusDiv,
                rejected.length > 0
                    ? `No valid files imported. ${rejected.length} file(s) were rejected.`
                    : 'No matching model files were found in the repository.',
                'error'
            );
        }
    } catch (error) {
        showStatus(statusDiv, `Network error: ${error.message}`, 'error');
    } finally {
        uploadBtn.disabled = false;
        uploadBtn.innerHTML = originalText;
    }
}

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function renderGithubBreakdown(container, imported, rejected, skipped) {
    if (!container) return;
    if (imported.length === 0 && rejected.length === 0 && skipped.length === 0) {
        container.innerHTML = '';
        return;
    }

    let html = '<div class="border rounded p-3 bg-light">';
    html += `<div class="fw-semibold mb-1">Import summary: ${imported.length} imported, ${rejected.length} rejected, ${skipped.length} omitted</div>`;

    if (rejected.length > 0) {
        html += '<div class="text-danger fw-semibold mt-2">Rejected files:</div><ul class="mb-1 ps-3">';
        rejected.forEach((item) => {
            const name = escapeHtml(item.relative_path || item.original_path || 'Unknown file');
            const reason = escapeHtml(item.reason || 'Validation failed');
            html += `<li class="text-danger"><strong>${name}</strong>: ${reason}</li>`;
        });
        html += '</ul>';
    }

    if (skipped.length > 0) {
        html += '<div class="text-muted fw-semibold mt-2">Omitted files:</div><ul class="mb-0 ps-3">';
        skipped.forEach((item) => {
            const name = escapeHtml(item.original_path || 'Unknown file');
            const reason = escapeHtml(item.reason || 'Omitted');
            html += `<li class="text-muted"><strong>${name}</strong>: ${reason}</li>`;
        });
        html += '</ul>';
    }

    html += '</div>';
    container.innerHTML = html;
}

function addFileToDropzone(tempFilename, originalPath) {
    if (typeof myDropzone === 'undefined' || !window.myDropzoneReady) {
        setTimeout(() => addFileToDropzone(tempFilename, originalPath), 200);
        return;
    }

    const displayName = originalPath.split('/').pop();
    const mockFile = {
        name: displayName,
        size: 0,
        type: 'text/plain',
        lastModified: Date.now(),
        lastModifiedDate: new Date(),
        tempFilename: tempFilename,
        status: Dropzone.SUCCESS,
        accepted: true,
    };

    myDropzone.files.push(mockFile);
    myDropzone.emit('addedfile', mockFile);
    myDropzone.emit('complete', mockFile);
}

function showStatus(element, message, type) {
    if (!element) return;
    const classMap = {
        info: 'text-muted',
        success: 'text-success',
        warning: 'text-warning',
        error: 'text-danger',
    };
    element.className = `mt-3 fs-7 ${classMap[type] || 'text-muted'}`;
    element.innerHTML = message;
}