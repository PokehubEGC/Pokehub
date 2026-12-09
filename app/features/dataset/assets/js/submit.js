function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, function (char) {
        return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char];
    });
}

function renderPartialImportSummary(container, result) {
    const imported = Array.isArray(result.imported) ? result.imported : [];
    const rejected = Array.isArray(result.rejected) ? result.rejected : [];

    const importedHtml = imported.length
        ? `<div class="mb-4">
                <h5 class="fw-bold text-success mb-2">Imported models (${imported.length})</h5>
                <ul class="mb-0 ps-4">
                    ${imported.map(item => `<li><code>${escapeHtml(item.relative_path || item.filename)}</code> <span class="badge badge-light-success">${escapeHtml((item.format || '').toUpperCase())}</span></li>`).join('')}
                </ul>
           </div>`
        : '';

    const rejectedHtml = rejected.length
        ? `<div class="mb-4">
                <h5 class="fw-bold text-danger mb-2">Rejected files (${rejected.length})</h5>
                <ul class="mb-0 ps-4">
                    ${rejected.map(item => `
                        <li class="mb-1">
                            <strong><code>${escapeHtml(item.filename)}</code></strong>: ${escapeHtml(item.reason)}
                        </li>
                    `).join('')}
                </ul>
           </div>`
        : '';

    container.className = 'alert alert-warning mt-5';
    container.innerHTML = `
        <h4 class="alert-heading fw-bold mb-3">Dataset created with partial import</h4>
        <p class="mb-4">${escapeHtml(result.message || 'Some files could not be imported.')}</p>
        ${importedHtml}
        ${rejectedHtml}
        <div class="mt-3">
            <a href="/datasets/list" class="btn btn-sm btn-primary">Continue to datasets</a>
        </div>
    `;
    container.classList.remove('d-none');
}

export function initializeSubmit() {
    const submitBtn = document.querySelector('[data-kt-stepper-action="submit"]');
    const continueBtn = document.querySelector('[data-kt-stepper-action="next"]');
    const errorContainer = document.getElementById("upload-error");

    if (!submitBtn || window.isEditMode) return;

    submitBtn.addEventListener('click', async function () {
        errorContainer.className = "alert alert-danger mt-5 d-none";
        errorContainer.innerHTML = "";

        const originalText = submitBtn.innerHTML;
        submitBtn.innerHTML = "Submitting...";
        submitBtn.disabled = true;
        continueBtn.disabled = true;

        const formData = new FormData();

        const datasetType = document.querySelector('input[name="dataset_type"]:checked')?.value || 'draft';
        formData.append("dataset_type", datasetType);

        // Dataset kind (uvl or pokehub)
        const datasetKind = document.querySelector('input[name="dataset_kind"]')?.value;
        if (datasetKind) {
            formData.append("dataset_kind", datasetKind);
        }

        // Dataset fields
        formData.append("title", document.querySelector('input[name="title"]').value);
        formData.append("description", tinymce.get("dataset_editor").getContent());
        formData.append("publication_type", document.querySelector('select[name="publication_type"]').value);
        formData.append("publication_doi", document.querySelector('input[name="publication_doi"]').value);

        const tagsRaw = document.querySelector("#tags").value;
        try {
            const parsed = JSON.parse(tagsRaw);
            parsed.forEach(tag => formData.append("tags[]", tag.value));
        } catch (e) {
            console.warn("Invalid tags JSON");
        }

        let index = 0;
        document.querySelectorAll('#authors-container input[name$="[name]"]').forEach(nameInput => {
            const authorRoot = nameInput.closest('.draggable');
            const affInput = authorRoot.querySelector('input[name$="[affiliation]"]');
            const orcidInput = authorRoot.querySelector('input[name$="[orcid]"]');

            const name = nameInput.value.trim();
            const affiliation = affInput?.value.trim() || "";
            const orcid = orcidInput?.value.trim() || "";

            if (name) {
                formData.append(`authors[${index}][name]`, name);
                formData.append(`authors[${index}][affiliation]`, affiliation);
                formData.append(`authors[${index}][orcid]`, orcid);
                index++;
            }
        });

        try {
            const response = await fetch("/datasets/upload", {
                method: "POST",
                body: formData,
            });

            const result = await response.json();

            if (response.ok) {
                const hasRejected = Array.isArray(result.rejected) && result.rejected.length > 0;
                if (hasRejected) {
                    renderPartialImportSummary(errorContainer, result);
                    submitBtn.disabled = true;
                    continueBtn.disabled = true;
                    return;
                }
                window.location.href = "/datasets/list";
            } else {
                const msg = result.error || JSON.stringify(result);
                errorContainer.innerHTML = `❌ ${escapeHtml(msg)}`;
                errorContainer.classList.remove("d-none");
            }

        } catch (error) {
            console.error("Error on submit:", error);
            errorContainer.innerHTML = "❌ Error connecting to the server. Please try again.";
            errorContainer.classList.remove("d-none");
        } finally {
            if (!errorContainer.classList.contains('alert-warning')) {
                submitBtn.innerHTML = originalText;
                submitBtn.disabled = false;
                continueBtn.disabled = false;
            } else {
                submitBtn.innerHTML = originalText;
            }
        }
    });
}