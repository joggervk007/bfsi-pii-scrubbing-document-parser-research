const toggleJsonBtn = document.getElementById("toggleJsonBtn");
const output = document.getElementById("output");
const chevron = document.getElementById("chevron");
const uploadForm = document.getElementById("uploadForm");
const fileInput = document.getElementById("fileInput");
const loading = document.getElementById("loading");
const outputPanel = document.getElementById("outputPanel");
const pdfViewersContainer = document.getElementById("pdfViewersContainer");
const jsonBox = document.getElementById("jsonBox");
const btnOriginal = document.getElementById("btnOriginal");
const btnScrubbed = document.getElementById("btnScrubbed");
const previewModal = document.getElementById("previewModal");
const previewBackdrop = document.getElementById("previewBackdrop");
const closePreviewBtn = document.getElementById("closePreviewBtn");
const previewTitle = document.getElementById("previewTitle");
const previewFrame = document.getElementById("previewFrame");
const previewImageWrap = document.getElementById("previewImageWrap");
const previewImage = document.getElementById("previewImage");
const statusText = document.getElementById("statusText");
const selectedFileName = document.getElementById("selectedFileName");
const originalViewerContainer = document.getElementById("originalViewerContainer");
const originalImageContainer = document.getElementById("originalImageContainer");
const scrubbedViewerContainer = document.getElementById("scrubbedViewerContainer");
const originalViewer = document.getElementById("originalViewer");
const scrubbedViewer = document.getElementById("scrubbedViewer");
const originalImage = document.getElementById("originalImage");

let originalDocumentUrl = "";
let scrubbedDocumentUrl = "";
let originalDocumentType = "pdf";

function setStatus(message) {
  statusText.textContent = message;
}

function closePreviewModal() {
  previewModal.classList.add("hidden");
  previewModal.setAttribute("aria-hidden", "true");
  previewFrame.classList.add("hidden");
  previewImageWrap.classList.add("hidden");
  previewFrame.src = "";
  previewImage.src = "";
}

function openPreviewModal(title, url, type) {
  if (!url) {
    return;
  }

  previewTitle.textContent = title;
  previewModal.classList.remove("hidden");
  previewModal.setAttribute("aria-hidden", "false");

  if (type === "image") {
    previewFrame.classList.add("hidden");
    previewImageWrap.classList.remove("hidden");
    previewImage.src = url;
    return;
  }

  previewImageWrap.classList.add("hidden");
  previewFrame.classList.remove("hidden");
  previewFrame.src = url;
}

function setOutputPanelVisible(isVisible) {
  if (!outputPanel) {
    return;
  }

  outputPanel.classList.toggle("hidden", !isVisible);
  outputPanel.style.display = isVisible ? "block" : "none";
}

function setJsonOutputVisible(isVisible) {
  output.classList.toggle("hidden", !isVisible);
  chevron.classList.toggle("rotate-90", isVisible);
}

function revealOutputPanel() {
  setOutputPanelVisible(true);
  setJsonOutputVisible(true);
  outputPanel?.scrollIntoView({ behavior: "smooth", block: "start" });
}

function resetViewers() {
  setOutputPanelVisible(false);
  setJsonOutputVisible(false);
  closePreviewModal();
  pdfViewersContainer.classList.add("hidden");
  originalViewerContainer.classList.add("hidden");
  scrubbedViewerContainer.classList.add("hidden");
  originalImageContainer.classList.add("hidden");

  jsonBox.textContent = "";
  btnOriginal.disabled = true;
  btnScrubbed.disabled = true;

  originalViewer.src = "";
  scrubbedViewer.src = "";
  originalImage.src = "";
  originalDocumentUrl = "";
  scrubbedDocumentUrl = "";
  originalDocumentType = "pdf";

  setStatus("Ready for upload");
}

function isPdfUrl(url) {
  return url?.toLowerCase().includes(".pdf");
}

toggleJsonBtn.addEventListener("click", () => {
  const shouldShow = output.classList.contains("hidden");
  setJsonOutputVisible(shouldShow);
});

closePreviewBtn.addEventListener("click", closePreviewModal);

previewBackdrop.addEventListener("click", (event) => {
  if (event.target === previewBackdrop) {
    closePreviewModal();
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !previewModal.classList.contains("hidden")) {
    closePreviewModal();
  }
});

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  selectedFileName.textContent = file
    ? `${file.name} (${Math.max(1, Math.round(file.size / 1024))} KB)`
    : "No file selected";
  setStatus(file ? "File selected" : "Ready for upload");
});

uploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();

  const file = fileInput.files[0];
  if (!file) {
    alert("Please select a file!");
    return;
  }

  const formData = new FormData();
  formData.append("file", file);

  loading.classList.remove("hidden");
  resetViewers();
  setStatus("Processing document");

  try {
    const response = await fetch("/scrubber/api/scrub", {
      method: "POST",
      body: formData,
    });
    const data = await response.json();

    loading.classList.add("hidden");
    revealOutputPanel();
    jsonBox.textContent = JSON.stringify(data, null, 2);
    setStatus("Processing completed");

    const originalURL = data.original_file_sas_url;
    const scrubbedURL = data.redacted_file_sas_url;
    originalDocumentUrl = originalURL || "";
    scrubbedDocumentUrl = scrubbedURL || "";
    originalDocumentType = originalURL && !isPdfUrl(originalURL) ? "image" : "pdf";

    if (originalURL || scrubbedURL) {
      pdfViewersContainer.classList.remove("hidden");
    }

    if (originalURL) {
      const originalTarget = isPdfUrl(originalURL)
        ? originalViewerContainer
        : originalImageContainer;

      originalTarget.classList.remove("hidden");
      if (originalTarget === originalViewerContainer) {
        originalViewer.src = originalURL;
      } else {
        originalImage.src = originalURL;
      }

      btnOriginal.disabled = false;
      btnOriginal.onclick = () => {
        openPreviewModal("Original document", originalDocumentUrl, originalDocumentType);
      };
    }

    if (scrubbedURL) {
      scrubbedViewerContainer.classList.remove("hidden");
      scrubbedViewer.src = scrubbedURL;

      btnScrubbed.disabled = false;
      btnScrubbed.onclick = () => {
        openPreviewModal("Scrubbed document", scrubbedDocumentUrl, "pdf");
      };
    }
  } catch (error) {
    loading.classList.add("hidden");
    revealOutputPanel();
    jsonBox.textContent = "Error: " + error.message;
    setStatus("Processing failed");
  }
});