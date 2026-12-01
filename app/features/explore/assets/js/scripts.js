import Mustache from 'mustache';

Mustache.tags = ['[[', ']]'];

document.addEventListener('DOMContentLoaded', () => {
    loadFiltersFromURL();
    bindFilters();
    setupDateValidation();
    runSearch(); // initial load
});

window.addEventListener('model-cart-downloaded', () => runSearch());

window.addEventListener('popstate', () => {
    loadFiltersFromURL();
    runSearch(true, { skipUrlSync: true });
});

function debounce(fn, delay = 300) {
    let timeoutId;
    return (...args) => {
        clearTimeout(timeoutId);
        timeoutId = setTimeout(() => fn(...args), delay);
    };
}

function loadFiltersFromURL() {
    const params = new URLSearchParams(window.location.search);

    document.getElementById('search-query').value = params.get('q') || '';
    document.getElementById('filter-publication-type').value = params.get('publication_type') || '';

    const authorInput = document.getElementById('filter-author');
    if (authorInput) {
        authorInput.value = params.get('author') || '';
    }

    const rawTags = params.getAll('tags')
        .flatMap(value => value.split(','))
        .map(tag => tag.trim())
        .filter(Boolean);
    document.getElementById('filter-tags').value = [...new Set(rawTags)].join(', ');

    document.getElementById('filter-date-from').value = params.get('date_from') || '';
    document.getElementById('filter-date-to').value = params.get('date_to') || '';
    document.getElementById('filter-features-min').value = params.get('features_min') || '';
    document.getElementById('filter-features-max').value = params.get('features_max') || '';
    document.getElementById('filter-models-min').value = params.get('models_min') || '';
    document.getElementById('filter-models-max').value = params.get('models_max') || '';
    document.getElementById('filter-year').value = params.get('year') || '';
    document.getElementById('filter-only-authors').checked = params.get('only_with_authors') === 'true';

    const sortingEl = document.getElementById('filter-sorting');
    const sorting = params.get('sorting') || 'newest';
    const hasOption = Array.from(sortingEl.options).some(opt => opt.value === sorting);
    sortingEl.value = hasOption ? sorting : 'newest';
}

function getFilterValues() {
    const authorInput = document.getElementById('filter-author');
    return {
        query: document.getElementById('search-query').value.trim(),
        publication_type: document.getElementById('filter-publication-type').value,
        author: authorInput ? authorInput.value.trim() : '',
        sorting: document.getElementById('filter-sorting').value,
        tags: document.getElementById('filter-tags').value
            .split(',')
            .map(t => t.trim())
            .filter(Boolean)
            .join(','),
        date_from: document.getElementById('filter-date-from').value,
        date_to: document.getElementById('filter-date-to').value,
        features_min: document.getElementById('filter-features-min').value,
        features_max: document.getElementById('filter-features-max').value,
        models_min: document.getElementById('filter-models-min').value,
        models_max: document.getElementById('filter-models-max').value,
        year: document.getElementById('filter-year').value,
        only_with_authors: document.getElementById('filter-only-authors').checked,
    };
}

function syncFiltersToURL(filters) {
    const urlParams = new URLSearchParams();

    if (filters.query) urlParams.set('q', filters.query);
    if (filters.publication_type) urlParams.set('publication_type', filters.publication_type);
    if (filters.author) urlParams.set('author', filters.author);
    if (filters.tags) urlParams.set('tags', filters.tags);
    if (filters.date_from) urlParams.set('date_from', filters.date_from);
    if (filters.date_to) urlParams.set('date_to', filters.date_to);
    if (filters.features_min) urlParams.set('features_min', filters.features_min);
    if (filters.features_max) urlParams.set('features_max', filters.features_max);
    if (filters.models_min) urlParams.set('models_min', filters.models_min);
    if (filters.models_max) urlParams.set('models_max', filters.models_max);
    if (filters.year) urlParams.set('year', filters.year);
    if (filters.only_with_authors) urlParams.set('only_with_authors', 'true');
    if (filters.sorting && filters.sorting !== 'newest') urlParams.set('sorting', filters.sorting);

    const qs = urlParams.toString();
    const nextUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
    const currentUrl = `${window.location.pathname}${window.location.search}`;
    if (nextUrl !== currentUrl) {
        window.history.replaceState(null, '', nextUrl);
    }
}

function setupDateValidation() {
    const fromInput = document.getElementById('filter-date-from');
    const toInput = document.getElementById('filter-date-to');
    const dateError = document.getElementById('date-error');

    if (!fromInput || !toInput) return;

    const validate = () => {
        const from = new Date(fromInput.value);
        const to = new Date(toInput.value);

        if (fromInput.value && toInput.value && to < from) {
            dateError.classList.remove('d-none');
            toInput.classList.add('is-invalid');
        } else {
            dateError.classList.add('d-none');
            toInput.classList.remove('is-invalid');
        }
    };

    fromInput.addEventListener('change', validate);
    toInput.addEventListener('change', validate);
}

const debouncedSearch = debounce(() => runSearch(true), 300);

function bindFilters() {
    ['#search-query', '#filter-author', '#filter-tags'].forEach(selector => {
        const el = document.querySelector(selector);
        if (el) {
            el.addEventListener('input', debouncedSearch);
        }
    });

    ['#filter-publication-type', '#filter-sorting', '#filter-date-from', '#filter-date-to', '#filter-features-min', '#filter-features-max', '#filter-models-min', '#filter-models-max', '#filter-year', '#filter-only-authors'].forEach(selector => {
        const el = document.querySelector(selector);
        if (el) {
            el.addEventListener('change', () => runSearch(true));
        }
    });

    const resultsContainer = document.getElementById('results-container');
    if (resultsContainer) {
        resultsContainer.addEventListener('click', (event) => {
            const tagButton = event.target.closest('.js-tag-filter');
            if (tagButton && tagButton.dataset.tag) {
                addTagToQuery(tagButton.dataset.tag);
            }
        });
    }

    document.getElementById('clear-filters').addEventListener('click', () => {
        document.getElementById('search-query').value = '';
        document.getElementById('filter-publication-type').value = '';
        const authorInput = document.getElementById('filter-author');
        if (authorInput) authorInput.value = '';
        document.getElementById('filter-sorting').value = 'newest';
        document.getElementById('filter-tags').value = '';
        document.getElementById('filter-date-from').value = '';
        document.getElementById('filter-date-to').value = '';
        document.getElementById('filter-features-min').value = '';
        document.getElementById('filter-features-max').value = '';
        document.getElementById('filter-models-min').value = '';
        document.getElementById('filter-models-max').value = '';
        document.getElementById('filter-year').value = '';
        document.getElementById('filter-only-authors').checked = false;
        runSearch(true);
    });
}

export function setPublicationTypeFilter(type) {
    document.getElementById('filter-publication-type').value = type;
    runSearch();
}

export function addTagToQuery(tag) {
    const cleanTag = (tag || '').trim();
    if (!cleanTag) return;

    const tagsInput = document.getElementById('filter-tags');
    const existing = tagsInput.value
        .split(',')
        .map(t => t.trim())
        .filter(Boolean);

    if (!existing.some(t => t.toLowerCase() === cleanTag.toLowerCase())) {
        existing.push(cleanTag);
    }
    tagsInput.value = existing.join(', ');
    runSearch(true);
}

let currentPage = 1;
const pageSize = 10;
let isFetching = false;
let activeController = null;
let latestRequestId = 0;
let hasMore = true;

// Track mouse button state to prevent DOM clearing mid-click
let isMouseDown = false;
document.addEventListener('mousedown', () => { isMouseDown = true; });
document.addEventListener('mouseup', () => { isMouseDown = false; });

function runSearch(reset = true, options = {}) {
    const { skipUrlSync = false } = options;
    const fromInput = document.getElementById('filter-date-from');
    const toInput = document.getElementById('filter-date-to');
    const dateError = document.getElementById('date-error');

    const fromDate = fromInput.value ? new Date(fromInput.value) : null;
    const toDate = toInput.value ? new Date(toInput.value) : null;

    if (fromDate && toDate && toDate < fromDate) {
        dateError?.classList.remove('d-none');
        toInput.classList.add('is-invalid');
        return;
    }

    dateError?.classList.add('d-none');
    toInput.classList.remove('is-invalid');

    let rangesValid = true;
    ['features', 'models'].forEach(name => {
        const minEl = document.getElementById(`filter-${name}-min`);
        const maxEl = document.getElementById(`filter-${name}-max`);
        const errEl = document.getElementById(`${name}-error`);
        const invalid = minEl.value !== '' && maxEl.value !== '' && Number(minEl.value) > Number(maxEl.value);
        errEl?.classList.toggle('d-none', !invalid);
        maxEl.classList.toggle('is-invalid', invalid);
        if (invalid) rangesValid = false;
    });
    if (!rangesValid) return;

    const filters = getFilterValues();

    if (reset) {
        if (!skipUrlSync) {
            syncFiltersToURL(filters);
        }
        currentPage = 1;
        hasMore = true;
        if (activeController) {
            activeController.abort();
        }
    } else if (isFetching || !hasMore) {
        return;
    }

    const params = new URLSearchParams({
        q: filters.query,
        publication_type: filters.publication_type,
        sorting: filters.sorting,
        page: currentPage,
        size: pageSize
    });

    if (filters.author) params.append('author', filters.author);
    if (filters.tags) params.append('tags', filters.tags);
    if (filters.date_from) params.append('date_from', filters.date_from);
    if (filters.date_to) params.append('date_to', filters.date_to);
    if (filters.features_min) params.append('features_min', filters.features_min);
    if (filters.features_max) params.append('features_max', filters.features_max);
    if (filters.models_min) params.append('models_min', filters.models_min);
    if (filters.models_max) params.append('models_max', filters.models_max);
    if (filters.year) params.append('year', filters.year);
    if (filters.only_with_authors) params.append('only_with_authors', 'true');

    const requestId = ++latestRequestId;
    const controller = new AbortController();
    activeController = controller;
    isFetching = true;

    if (reset) {
        renderSkeletons(3);
    } else {
        renderSkeletons(1, /* append */ true);
    }

    fetch(`/api/v1/search?${params.toString()}`, { signal: controller.signal })
        .then(res => res.json())
        .then(data => {
            if (requestId !== latestRequestId) {
                return;
            }

            const append = !reset;
            if (data.results.length < pageSize) {
                hasMore = false;
            }
            renderResults(data.results, append);

            if (data.results.length > 0) {
                currentPage++;
            }
        })
        .catch(err => {
            if (err.name !== 'AbortError') {
                console.error('Search failed', err);
            }
        })
        .finally(() => {
            if (activeController === controller) {
                activeController = null;
                isFetching = false;
            }
            clearSkeletons();
        });
}

window.addEventListener('scroll', () => {
    if (window.innerHeight + window.scrollY >= document.body.offsetHeight - 200) {
        runSearch(false); // load more without resetting
    }
});

function renderResults(results, append = false) {
    // If the user has a mouse button held down (mid-click), defer the render
    // so we don't destroy the link element between mousedown and mouseup.
    if (!append && isMouseDown) {
        document.addEventListener('mouseup', function handler() {
            document.removeEventListener('mouseup', handler);
            renderResults(results, append);
        }, { once: true });
        return;
    }

    const container = document.getElementById('results-container');
    const notFound = document.getElementById('no-results');

    clearSkeletons();

    if (!append) {
        container.innerHTML = '';
    }

    if (!results || results.length === 0) {
        if (!append) notFound.classList.remove('d-none');
        return;
    }

    notFound.classList.add('d-none');

    const datasetTemplate = document.getElementById('result-template').innerHTML;
    const hubfileTemplate = document.getElementById('hubfile-template').innerHTML;

    results.forEach(result => {
        let html = '';
        if (result.type === 'dataset') {
            if (result.likes === undefined) result.likes = 0;
            if (result.dislikes === undefined) result.dislikes = 0;
            if (result.download_count === undefined) result.download_count = 0;
            if (result.view_count === undefined) result.view_count = 0;
            html = Mustache.render(datasetTemplate, result);
        } else if (result.type === 'hubfile') {
            html = Mustache.render(hubfileTemplate, result);
        }
        container.insertAdjacentHTML('beforeend', html);
    });

    // Reprocesar iconos Keen
    if (typeof KTIcon !== 'undefined' && KTIcon.update) {
        KTIcon.update();
    }

    // Reprocesar tooltips Bootstrap
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => {
        new bootstrap.Tooltip(el);
    });
}

// --- Skeleton loaders -------------------------------------------------
function renderSkeletons(count, append = false) {
    const container = document.getElementById('results-container');
    const tpl = document.getElementById('dataset-skeleton-template');
    if (!container || !tpl) return;
    if (!append) container.innerHTML = '';
    document.getElementById('no-results')?.classList.add('d-none');
    for (let i = 0; i < count; i++) {
        const node = tpl.content.firstElementChild.cloneNode(true);
        node.classList.add('js-skeleton-placeholder');
        container.appendChild(node);
    }
}

function clearSkeletons() {
    document.querySelectorAll('.js-skeleton-placeholder').forEach(el => el.remove());
}
