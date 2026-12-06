import os 
from PyPDF2 import PdfReader
from src.config import ALLOWED_FILE_TYPES,MAX_FILE_SIZE,MAX_PAGES
from src.logger import logger

class ValidationError(Exception):
    pass

def validate_file(file_path:str) -> bool:
    if not os.path.exists(file_path):
        raise ValidationError(f"File not found :{file_path}")
    ext=os.path.splitext(file_path)[1].lower().replace(".","")

    if ext not in ALLOWED_FILE_TYPES:
        raise ValidationError(f"Unsupported file type '{ext}'. Allowed types: {','.join(ALLOWED_FILE_TYPES)}")
    size_mb=os.path.getsize(file_path)/(1024*1024)
    if size_mb > MAX_FILE_SIZE:
        raise ValidationError(f"File size {size_mb:.2f}MB exceeds limit of  {MAX_FILE_SIZE}MB.")
    if ext=="pdf":
        try:
            reader=PdfReader(file_path)
            page_count=len(reader.pages)

        except Exception as e:
            raise ValidationError(f"Failed to read PDF:{e}")
        
        if page_count>MAX_PAGES:
            raise ValidationError(f"PDF has {page_count} pages. Limit is {MAX_PAGES}.")
        
    logger.info(
        f"File '{os.path.basename(file_path)}' validated Successfully"
        f"(Type:{ext.upper()},Size:{size_mb:.2f}MB)"
    )

    return True
