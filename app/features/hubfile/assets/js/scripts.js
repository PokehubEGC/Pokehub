import { FeatureModel } from "uvl-parser";

document.addEventListener("DOMContentLoaded", function () {
    Dropzone.autoDiscover = false;

    const id = "#uvl_dropzone";
    const zoneEl = document.querySelector(id);
    const previewNode = zoneEl.querySelector(".dropzone-item");
    previewNode.id = "";
    const previewTemplate = previewNode.parentNode.innerHTML;
    previewNode.parentNode.removeChild(previewNode);

    // Crear Dropzone
    const acceptedFilesAttr = zoneEl.dataset.acceptedFiles || ".uvl,.json,.zip";
    window.myDropzone = new Dropzone(id, {
        url: "/hubfile/upload",
        autoProcessQueue: true,
        acceptedFiles: acceptedFilesAttr,
        parallelUploads: 20,
        previewTemplate: previewTemplate,
        previewsContainer: id + " .dropzone-items",
        clickable: id + " .dropzone-select",
        accept: function (file, done) {
            // Limit in bytes (100 MB decimal)
            const maxZipSize = 100 * 1000 * 1000;

            if (file.name.toLowerCase().endsWith(".zip") && file.size > maxZipSize) {
                const sizeMB = (file.size / 1000000).toFixed(1); // in MB with 1 decimal
                done(`ZIP file too big (${sizeMB} MB). Max size is 100 MB.`);
                return;
            }

            const modelFiles = this.files.filter(f => {
                const lower = f.name?.toLowerCase() || "";
                return lower.endsWith(".uvl") || lower.endsWith(".json");
            });
            if (modelFiles.length > 20) {
                done("You tried to upload more than 20 files. Please use a ZIP instead.");
            } else {
                done();
            }
        }

    });


    window.myDropzoneReady = true;
    document.dispatchEvent(new Event("myDropzoneReady"));

    myDropzone.on("removedfile", function () {
    // Any error files left?
    const hasErrors = this.files.some(f => f.status === Dropzone.ERROR);

    if (!hasErrors) {
        const errBox = document.getElementById("upload-error");
        if (errBox) {
            errBox.classList.add("d-none");
            errBox.innerHTML = "";
        }
    }
});


    /*
     * "Clear all" button
     */
    const clearBtn = document.getElementById("clear-all-btn");
    if (clearBtn) {
        clearBtn.style.display = "none";

        clearBtn.addEventListener("click", function (e) {
            e.preventDefault();

            // Backend cleanup
            fetch("/hubfile/clear_temp", { method: "POST" })
                .catch(err => console.error("Error cleaning backend:", err));

            // Visual cleanup
            myDropzone.removeAllFiles(true);
            updateStep2Summary();
            updatePagination(myDropzone.files);
            clearBtn.style.display = "none";

            // Hide error message
            const errBox = document.getElementById("upload-error");
            if (errBox) {
                errBox.classList.add("d-none");
                errBox.innerHTML = "";
            }
        });

        myDropzone.on("addedfile", function () {
            if (myDropzone.files.length > 0) {
                clearBtn.style.display = "inline-block";
            }
        });

        myDropzone.on("removedfile", function () {
            if (myDropzone.files.length === 0) {
                clearBtn.style.display = "none";
            }
        });
    }

    /*
     * Pagination
     */
    const filesPerPage = 5;
    let currentPage = 1;
    let totalPages = 1;
    let paginationContainer = document.querySelector(".pagination");
    if (!paginationContainer) {
        paginationContainer = document.createElement("ul");
        paginationContainer.classList.add("pagination", "mt-3");
        document.querySelector("#uvl_dropzone").parentNode.appendChild(paginationContainer);
    }

    function updatePagination(files) {
        const totalFiles = files.length;
        totalPages = Math.ceil(totalFiles / filesPerPage);
        if (currentPage > totalPages) currentPage = totalPages || 1;

        files.forEach((file, index) => {
            const start = (currentPage - 1) * filesPerPage;
            const end = currentPage * filesPerPage;
            file.previewElement.style.display = index >= start && index < end ? "" : "none";
        });

        renderPagination();
    }

    function renderPagination() {
        paginationContainer.innerHTML = "";
        if (myDropzone.files.length === 0) {
            paginationContainer.style.display = "none";
            return;
        } else {
            paginationContainer.style.display = "flex";
        }

        const prevButton = document.createElement("li");
        prevButton.classList.add("page-item", "previous");
        if (currentPage === 1) prevButton.classList.add("disabled");
        prevButton.innerHTML = `<a href="#" class="page-link"><i class="previous"></i></a>`;
        prevButton.addEventListener("click", e => {
            e.preventDefault();
            if (currentPage > 1) {
                currentPage--;
                updatePagination(myDropzone.files);
            }
        });
        paginationContainer.appendChild(prevButton);

        for (let i = 1; i <= totalPages; i++) {
            const pageButton = document.createElement("li");
            pageButton.classList.add("page-item");
            if (i === currentPage) pageButton.classList.add("active");
            pageButton.innerHTML = `<a href="#" class="page-link">${i}</a>`;
            pageButton.addEventListener("click", e => {
                e.preventDefault();
                currentPage = i;
                updatePagination(myDropzone.files);
            });
            paginationContainer.appendChild(pageButton);
        }

        const nextButton = document.createElement("li");
        nextButton.classList.add("page-item", "next");
        if (currentPage === totalPages || totalPages === 0) nextButton.classList.add("disabled");
        nextButton.innerHTML = `<a href="#" class="page-link"><i class="next"></i></a>`;
        nextButton.addEventListener("click", e => {
            e.preventDefault();
            if (currentPage < totalPages) {
                currentPage++;
                updatePagination(myDropzone.files);
            }
        });
        paginationContainer.appendChild(nextButton);
    }

    const fileLabel = zoneEl.dataset.fileLabel || "UVL file";

    function updateStep2Summary() {
        const step2SummaryDiv = document.getElementById("step_2_summary");
        const fileCount = myDropzone.files.length;
        if (fileCount > 0) {
            step2SummaryDiv.innerHTML = `
                <span class="badge badge-circle badge-outline badge-primary">${fileCount}</span>
                ${fileLabel}${fileCount > 1 ? "s" : ""} uploaded
            `;
        } else {
            step2SummaryDiv.innerHTML = `No ${fileLabel}s uploaded yet`;
        }
    }

    function addImportedBadge(file, label = "Imported") {
        if (!file?.previewElement) {
            return;
        }

        const fileContainer = file.previewElement.querySelector(".dropzone-file");
        if (!fileContainer || fileContainer.querySelector(".dropzone-imported-badge")) {
            return;
        }

        const importedBadge = document.createElement("div");
        importedBadge.classList.add("dropzone-file-success", "dropzone-imported-badge");
        importedBadge.innerHTML = `<span class="badge bg-info">${label}</span>`;
        fileContainer.appendChild(importedBadge);
    }

    function preloadUploadedFile(fileInfo) {
        const mockFile = {
            name: fileInfo.name,
            size: fileInfo.size || 0,
            accepted: true,
            status: Dropzone.SUCCESS,
            uploadedToServer: true,
            serverFilename: fileInfo.serverFilename,
            preloaded: true,
            upload: {
                uuid: fileInfo.uuid || null
            }
        };

        myDropzone.files.push(mockFile);
        myDropzone.emit("addedfile", mockFile);
        addImportedBadge(mockFile);
        myDropzone.emit("success", mockFile, { filename: fileInfo.serverFilename });
        myDropzone.emit("complete", mockFile);
        updateStep2Summary();
        updatePagination(myDropzone.files);
    }

    /*
     * Syntactic validation of .uvl files
     */
    myDropzone.on("addedfile", function (file) {
        // Persist UUID
        file.upload = file.upload || {};
        if (!file.upload.uuid) file.upload.uuid = crypto.randomUUID();

        const ext = (file.name.split(".").pop() || "").toLowerCase();

        if (file.preloaded || !(file instanceof Blob)) {
            updateStep2Summary();
            updatePagination(this.files);
            return;
        }

        if (ext === "uvl") {
            const reader = new FileReader();
            reader.onload = event => {
                try {
                    const fm = new FeatureModel(event.target.result);
                    fm.getFeatureModel();

                    const ok = document.createElement("div");
                    ok.classList.add("dropzone-file-success");
                    ok.innerHTML = `<span class="badge bg-success">Valid syntax</span>`;
                    file.previewElement.querySelector(".dropzone-file").appendChild(ok);

                    updateStep2Summary();
                } catch (error) {
                    const persistentError = document.createElement("div");
                    persistentError.classList.add("alert", "alert-danger", "mt-2", "p-2");
                    persistentError.innerHTML = `<strong>Error:</strong> Syntax error: ${error.message}`;
                    file.previewElement.querySelector(".dropzone-file").appendChild(persistentError);
                    file.previewElement.classList.add("dropzone-invalid");
                }
            };
            reader.readAsText(file);
        } else if (ext === "json") {
            const reader = new FileReader();
            reader.onload = event => {
                try {
                    const parsed = JSON.parse(event.target.result);
                    if (!parsed || typeof parsed !== "object" || !parsed.tags || !Array.isArray(parsed.equipo) || parsed.equipo.length < 1) {
                        throw new Error("Pokéhub JSON must contain 'tags' and a non-empty 'equipo' array.");
                    }

                    const ok = document.createElement("div");
                    ok.classList.add("dropzone-file-success");
                    ok.innerHTML = `<span class="badge bg-success">Valid Pokéhub JSON</span>`;
                    file.previewElement.querySelector(".dropzone-file").appendChild(ok);

                    updateStep2Summary();
                } catch (error) {
                    const persistentError = document.createElement("div");
                    persistentError.classList.add("alert", "alert-danger", "mt-2", "p-2");
                    persistentError.innerHTML = `<strong>Error:</strong> Invalid JSON: ${error.message}`;
                    file.previewElement.querySelector(".dropzone-file").appendChild(persistentError);
                    file.previewElement.classList.add("dropzone-invalid");
                }
            };
            reader.readAsText(file);
        }

        updatePagination(this.files);
    });

    // Attach uuid on upload
    myDropzone.on("sending", function (file, xhr, formData) {
        file.upload = file.upload || {};
        formData.append("uuid", file.upload.uuid);
    });

    // Mark as uploaded
    myDropzone.on("success", function (file, response) {
        // Trust the backend to always return { filename: "..." }
        file.serverFilename = response.filename;
        file.uploadedToServer = true;
    });

    // Delete on server
    myDropzone.on("removedfile", function (file) {
        if (!file.uploadedToServer) return;

        fetch("/hubfile/delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                filename: file.serverFilename,
                uuid: file.upload.uuid
            }),
        })
            .then(res => {
                if (!res.ok) throw new Error("Error deleting file from server");
                updatePagination(myDropzone.files);
                updateStep2Summary();
            })
            .catch(err => console.error("Error deleting the file:", err));
    });

    myDropzone.on("error", function (file, message) {
        const errBox = document.getElementById("upload-error");
        if (!errBox) return;

        const escapeHtml = (text) =>
            String(text)
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;");

        let html = "";
        if (typeof message === "string") {
            html = escapeHtml(message);
        } else if (message && typeof message === "object") {
            const mainMsg = message.message || message.error || "Error uploading file";
            html = `<strong>${escapeHtml(mainMsg)}</strong>`;

            const rejected = message.rejected_files || message.errors || message.details;
            if (Array.isArray(rejected) && rejected.length > 0) {
                const items = rejected
                    .map((item) => {
                        if (typeof item === "string") return `<li>${escapeHtml(item)}</li>`;
                        const name = item.filename || item.file || item.name || "Unknown file";
                        const reason = item.reason || item.error || item.message || "Rejected";
                        return `<li><strong>${escapeHtml(name)}</strong>: ${escapeHtml(reason)}</li>`;
                    })
                    .join("");
                html += `<ul class="mb-0 mt-2 ps-3">${items}</ul>`;
            }
        } else {
            html = "Unexpected upload error";
        }

        errBox.classList.remove("d-none");
        errBox.innerHTML = html;
    });
    const initialDropzoneFiles = Array.isArray(window.initialDropzoneFiles) ? window.initialDropzoneFiles : [];
    initialDropzoneFiles.forEach(preloadUploadedFile);
});
