"""Resume storage. Local disk for now: replace these functions with IIT Mentors' storage at merge time.
Tsenta cannot download from your computer, so live applications still need a public URL."""
import os

MAX_BYTES = 5 * 1024 * 1024  # Tsenta's limit
FOLDER = "uploads"           # ignored by git, never served as a static folder


def path_for(user_id):
    return os.path.abspath(os.path.join(FOLDER, f"u{int(user_id)}.pdf"))  # name chosen by us, not the upload


def save(user_id, file_storage):
    """Returns an error message, or None when saved."""
    if not file_storage or not file_storage.filename:
        return "Choose a PDF file first."
    data = file_storage.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return "The resume must be 5 MB or smaller."
    if not data.startswith(b"%PDF-"):  # check the content, not just the file name
        return "That file is not a PDF."
    os.makedirs(FOLDER, exist_ok=True)
    with open(path_for(user_id), "wb") as f:
        f.write(data)
    return None


def exists(user_id):
    return os.path.exists(path_for(user_id))


def delete(user_id):
    if exists(user_id):
        os.remove(path_for(user_id))
