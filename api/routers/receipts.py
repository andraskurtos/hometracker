from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
import psycopg2
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel
from typing import List, Optional
from uuid import UUID
from routers.auth import get_current_user_id
from config import (
    DB_CONFIG,
    DEFAULT_OCR_ENGINE,
    logger,
    get_public_models,
    get_public_ocr_engines,
    get_model_config,
    is_valid_ocr_engine,
)
from ocr import EmptyOCRError, MissingOCRLanguageError, OCRError
from receipt_reader import ReceiptReader as reader
from routers.push import send_push_to_user, get_user_display_info

router = APIRouter(
    prefix="/api/receipts",
    tags=["Receipts"]
)

class OwnerUpdate(BaseModel):
    id: str # user_id
    amount: float

class OwnersUpdate(BaseModel):
    owners: List[OwnerUpdate]

OwnerUpdate.model_rebuild()
OwnersUpdate.model_rebuild()

class ReceiptItemUpdate(BaseModel):
    name: Optional[str] = None
    size: Optional[float] = None
    quantity: Optional[float] = None
    price_paid: Optional[float] = None

ReceiptItemUpdate.model_rebuild()

@router.get("/models")
def list_receipt_models(user_id: str = Depends(get_current_user_id)):
    """Returns server-configured receipt parsing models and OCR engines."""
    return {
        "status": "success",
        "data": get_public_models(),
        "ocr_engines": get_public_ocr_engines(),
    }


@router.post("/parse")
async def parse_receipt(
                        household_id: str,
                        file: UploadFile = File(...),
                        model_id: str = Form("gemini"),
                        multimodal: bool = Form(True),
                        validate_receipt: bool = Form(False, alias="validate"),
                        ocr_engine: str = Form(DEFAULT_OCR_ENGINE),
                        user_id: str=Depends(get_current_user_id)
                        ):
    
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="File must be an image.")

    model_config = get_model_config(model_id)
    if model_config is None:
        raise HTTPException(status_code=400, detail=f"Unknown model '{model_id}'.")
    if not model_config.get("configured", False):
        raise HTTPException(status_code=400, detail=f"Model '{model_id}' is not configured on the server.")
    if multimodal and not model_config.get("supports_multimodal", False):
        raise HTTPException(status_code=400, detail=f"Model '{model_id}' does not support multimodal parsing.")
    normalized_ocr_engine = (ocr_engine or DEFAULT_OCR_ENGINE).strip().lower()
    if not multimodal and not is_valid_ocr_engine(normalized_ocr_engine):
        raise HTTPException(status_code=400, detail=f"Unknown OCR engine '{ocr_engine}'.")

    conn = None
    cur = None
    try:
        logger.info(
            f"Processing receipt for household {household_id} by user {user_id} "
            f"(model={model_id}, multimodal={multimodal}, ocr_engine={None if multimodal else normalized_ocr_engine}, validate={validate_receipt})"
        )
        # 1. Parse receipt using selected model and mode (multimodal vision or OCR + LLM)
        parsed_data, parse_meta = reader.get_receipt_data(
            file.file,
            model_config=model_config,
            multimodal=multimodal,
            validate=validate_receipt,
            ocr_engine=normalized_ocr_engine,
        )
        logger.info("request processed")
        # 2. Connect to the database
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor()
        # --- DATABASE INSERTION PIPELINE ---
        
        cur.execute("SELECT 1 FROM household_members WHERE household_id = %s AND user_id = %s", (household_id, user_id))
        if not cur.fetchone():
            raise HTTPException(status_code=403, detail="You are not a member of this household")  
        
        # Step A: UPSERT STORE
        # If the store exists, DO UPDATE just sets the name to itself so we can use RETURNING id.
        cur.execute("""
            INSERT INTO stores (name) 
            VALUES (%s)
            ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
            RETURNING id;
        """, (parsed_data["store"]["name"],))
        store_id = cur.fetchone()[0]

        # Step B: INSERT RECEIPT
        cur.execute("""
            INSERT INTO receipts (
                store_id,
                total,
                payment_method,
                household_id,
                payee,
                parse_model,
                parse_multimodal,
                ocr_engine,
                ocr_duration_ms,
                llm_duration_ms,
                prompt_tokens,
                completion_tokens,
                ocr_raw_text,
                validation_enabled,
                validation_ran,
                validation_accepted,
                validation_duration_ms,
                validation_prompt_tokens,
                validation_completion_tokens,
                validation_initial_diff,
                validation_final_diff,
                validation_notes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id;
        """, (
            store_id, 
            parsed_data["receipt"]["total_amount"], 
            parsed_data["receipt"]["payment_method"],
            household_id,
            user_id,
            parse_meta["model"],
            parse_meta["multimodal"],
            parse_meta.get("ocr_engine"),
            parse_meta["ocr_duration_ms"],
            parse_meta["llm_duration_ms"],
            parse_meta["prompt_tokens"],
            parse_meta["completion_tokens"],
            parse_meta["ocr_raw_text"],
            parse_meta.get("validation_enabled"),
            parse_meta.get("validation_ran"),
            parse_meta.get("validation_accepted"),
            parse_meta.get("validation_duration_ms"),
            parse_meta.get("validation_prompt_tokens"),
            parse_meta.get("validation_completion_tokens"),
            parse_meta.get("validation_initial_diff"),
            parse_meta.get("validation_final_diff"),
            parse_meta.get("validation_notes"),
        ))
        receipt_id = cur.fetchone()[0]

        # Step C: UPSERT ITEMS & INSERT RECEIPT_ITEMS (The Merge Table)
        for item in parsed_data["items"]:
            
            # 1. Upsert the Item into the Catalog
            # If the receipt_name already exists, we keep the existing catalog name
            # but we still return the ID so we can link it.
            cur.execute("""
                INSERT INTO items (receipt_name, name, size, size_type)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (receipt_name) DO UPDATE 
                SET receipt_name = EXCLUDED.receipt_name
                RETURNING id;
            """, (
                item["receipt_name"], 
                item["name"], 
                item.get("size"), 
                item["size_type"]
            ))
            item_id = cur.fetchone()[0]

            # 2. Insert the specific transaction into the Merge Table
            cur.execute("""
                INSERT INTO receipt_items (receipt_id, item_id, quantity, price_paid)
                VALUES (%s, %s, %s, %s)
                RETURNING id;
            """, (receipt_id, item_id, item["quantity"], item["price_paid"]))
            
            receipt_item_id = cur.fetchone()[0]
            
            # Initial owner is the payee with 100% of the amount
            total_item_price = round(float(item["quantity"]) * float(item["price_paid"]), 2)
            cur.execute("""
                            INSERT INTO item_owners (receipt_item_id, user_id, amount)
                            VALUES (%s, %s, %s);
                        """, (receipt_item_id, user_id, total_item_price))
            
        # --- END PIPELINE ---
        
        # Commit the transaction to save to disk
        conn.commit()
        cur.close()

        # --- PUSH NOTIFICATIONS ---
        # Notify all other members of the household that a receipt was added.
        # Runs after commit so a notification failure never rolls back the receipt.
        try:
            actor     = get_user_display_info(user_id)
            store     = parsed_data.get("store", {}).get("name", "a store")
            total     = parsed_data.get("receipt", {}).get("total_amount", "")
            total_str = f" ({total})" if total else ""
            title     = "New receipt added"
            body      = f"{actor['display_name']} added a receipt from {store}{total_str}"
            icon      = actor["icon_url"]

            notif_conn = psycopg2.connect(**DB_CONFIG)
            notif_cur  = notif_conn.cursor(cursor_factory=RealDictCursor)
            notif_cur.execute("""
                SELECT user_id FROM household_members
                WHERE household_id = %s AND user_id != %s AND is_active = TRUE
            """, (household_id, user_id))
            other_members = notif_cur.fetchall()
            notif_cur.close()
            notif_conn.close()

            for member in other_members:
                send_push_to_user(str(member["user_id"]), title, body, "/", icon)
        except Exception as push_err:
            logger.warning(f"Push notification failed for receipt {receipt_id}: {push_err}")
        # --- END PUSH ---

        return {
            "status": "success",
            "message": f"Saved receipt {receipt_id} to household {household_id}",
            "data": parsed_data,
            "parse_meta": parse_meta,
        }

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except EmptyOCRError as e:
        if conn:
            conn.rollback()
        logger.warning(f"Empty OCR output: {e}")
        raise HTTPException(status_code=422, detail=str(e))
    except MissingOCRLanguageError as e:
        if conn:
            conn.rollback()
        logger.error(f"Missing OCR language pack: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    except OCRError as e:
        if conn:
            conn.rollback()
        logger.error(f"OCR error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        if conn:
            conn.rollback()
        logger.error(f"Error parsing receipt: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            if cur: cur.close()
            if conn: conn.close()
            
@router.get("/{household_id}")
def get_household_receipts(household_id: str, user_id: str = Depends(get_current_user_id)):
    """
    Retrieves all receipts for a specific household, including items and ownership shares.
    """
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # Verify membership
        cur.execute("SELECT 1 FROM household_members WHERE household_id = %s AND user_id = %s", (household_id, user_id))
        if not cur.fetchone():
            raise HTTPException(status_code=403, detail="You are not a member of this household")

        # 1. Fetch all receipts for the household
        cur.execute("""
            SELECT 
                r.id as receipt_id, 
                r.total as total_amount, 
                r.payment_method, 
                r.created_at,
                r.payee,
                r.parse_model,
                r.parse_multimodal,
                r.ocr_engine,
                r.ocr_duration_ms,
                r.llm_duration_ms,
                r.prompt_tokens,
                r.completion_tokens,
                r.ocr_raw_text,
                r.validation_enabled,
                r.validation_ran,
                r.validation_accepted,
                r.validation_duration_ms,
                r.validation_prompt_tokens,
                r.validation_completion_tokens,
                r.validation_initial_diff,
                r.validation_final_diff,
                r.validation_notes,
                s.name as store_name
            FROM receipts r
            JOIN stores s ON r.store_id = s.id
            WHERE r.household_id = %s
            ORDER BY r.created_at DESC;
        """, (household_id,))
        receipts_data = cur.fetchall()
        
        # 2. Fetch items and their owners for the household's receipts
        cur.execute("""
            SELECT 
                ri.receipt_id,
                ri.id,
                i.receipt_name,
                i.name,
                i.size,
                i.size_type,
                ri.quantity,
                ri.price_paid,
                COALESCE(
                    json_agg(
                        json_build_object(
                            'id', io.user_id,
                            'amount', io.amount,
                            'settled', io.settled
                        )
                    ) FILTER (WHERE io.id IS NOT NULL),
                    '[]'
                ) as owners
            FROM receipt_items ri
            JOIN items i ON ri.item_id = i.id
            JOIN receipts r ON ri.receipt_id = r.id
            LEFT JOIN item_owners io ON ri.id = io.receipt_item_id
            WHERE r.household_id = %s
            GROUP BY ri.id, i.id;
        """, (household_id,))
        all_items = cur.fetchall()
        
        items_by_receipt = {}
        for item in all_items:
            r_id = item["receipt_id"]
            if r_id not in items_by_receipt:
                items_by_receipt[r_id] = []
            
            item_data = dict(item)
            del item_data["receipt_id"]
            # Convert decimal back to float for JSON
            for o in item_data['owners']:
                o['amount'] = float(o['amount'])
            items_by_receipt[r_id].append(item_data)
        
        final_output = []
        for receipt in receipts_data:
            r_id = receipt["receipt_id"]
            parse_meta = None
            if receipt["parse_model"] is not None:
                parse_meta = {
                    "model": receipt["parse_model"],
                    "multimodal": receipt["parse_multimodal"],
                    "ocr_engine": receipt.get("ocr_engine"),
                    "ocr_duration_ms": receipt["ocr_duration_ms"],
                    "llm_duration_ms": receipt["llm_duration_ms"],
                    "prompt_tokens": receipt["prompt_tokens"],
                    "completion_tokens": receipt["completion_tokens"],
                    "ocr_raw_text": receipt["ocr_raw_text"],
                    "validation_enabled": receipt.get("validation_enabled"),
                    "validation_ran": receipt.get("validation_ran"),
                    "validation_accepted": receipt.get("validation_accepted"),
                    "validation_duration_ms": receipt.get("validation_duration_ms"),
                    "validation_prompt_tokens": receipt.get("validation_prompt_tokens"),
                    "validation_completion_tokens": receipt.get("validation_completion_tokens"),
                    "validation_initial_diff": (
                        float(receipt["validation_initial_diff"])
                        if receipt.get("validation_initial_diff") is not None
                        else None
                    ),
                    "validation_final_diff": (
                        float(receipt["validation_final_diff"])
                        if receipt.get("validation_final_diff") is not None
                        else None
                    ),
                    "validation_notes": receipt.get("validation_notes"),
                }
            final_output.append({
                "id": r_id,
                "store": {"name": receipt["store_name"]},
                "total_amount": float(receipt["total_amount"]),
                "payment_method": receipt["payment_method"],
                "created_at": receipt["created_at"].isoformat(),
                "payee": receipt["payee"],
                "parse_meta": parse_meta,
                "items": items_by_receipt.get(r_id, [])
            })

        return {
            "status": "success",
            "data": final_output
        }

    except Exception as e:
        logger.error(f"Error fetching receipts: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            cur.close()
            conn.close()

@router.put("/{receipt_id}/{receipt_item_id}")
def update_item_owners(
    receipt_id: UUID,
    receipt_item_id: UUID,
    payload: OwnersUpdate,
    user_id: str = Depends(get_current_user_id)
):
    """
    Updates owners for a specific receipt item.
    URL: /api/receipts/{receipt_id}/{receipt_item_id}
    """
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # 1. Verify that the receipt exists and the requester is the payee
        cur.execute("""
            SELECT payee FROM receipts WHERE id = %s;
        """, (receipt_id,))
        
        receipt = cur.fetchone()
        if not receipt:
            raise HTTPException(status_code=404, detail="Receipt not found")
            
        if receipt['payee'] != user_id:
            raise HTTPException(status_code=403, detail="Access denied: Only the payee can modify splitting")

        # 1.5 Strict Lock: Verify if any existing owners are already 'pending' or 'settled'
        cur.execute("SELECT 1 FROM item_owners WHERE receipt_item_id = %s AND settled != 'unsettled'", (receipt_item_id,))
        if cur.fetchone():
            raise HTTPException(status_code=403, detail="Strict Lock: This item cannot be re-split as a settlement has already been initiated or completed.")

        # 2. Verify that the receipt_item actually belongs to the receipt and get its total price
        cur.execute("SELECT quantity, price_paid FROM receipt_items WHERE id = %s AND receipt_id = %s", (receipt_item_id, receipt_id))
        ri = cur.fetchone()
        if not ri:
            raise HTTPException(status_code=404, detail="Item not found for this receipt")
        
        target_total = round(float(ri["quantity"]) * float(ri["price_paid"]), 2)

        # 3. Validation: Total amount should match target_total (allow small epsilon for float precision)
        total_amount = sum(o.amount for o in payload.owners)
        if abs(total_amount - target_total) > 0.001:
            raise HTTPException(status_code=400, detail=f"Total amount must be {target_total} (got {total_amount})")

        # 4. Atomic update: Delete old owners, Insert new ones
        cur.execute("DELETE FROM item_owners WHERE receipt_item_id = %s", (receipt_item_id,))
        
        for owner in payload.owners:
            cur.execute("""
                INSERT INTO item_owners (receipt_item_id, user_id, amount)
                VALUES (%s, %s, %s)
            """, (receipt_item_id, owner.id, owner.amount))
            
        conn.commit()
        return {"status": "success", "message": "Item owners updated successfully"}

    except HTTPException:
        if conn: conn.rollback()
        raise
    except Exception as e:
        if conn: conn.rollback()
        logger.error(f"Error updating item owners: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
    finally:
        if conn:
            cur.close()
            conn.close()

@router.get("/{receipt_id}/debts")
def get_receipt_debts(
    receipt_id: UUID,
    user_id: str = Depends(get_current_user_id)
):
    """
    Calculates debts for a specific receipt.
    Returns the payee and the share of each household member.
    """
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # 1. Verify membership and get payee
        cur.execute("""
            SELECT r.payee, r.household_id FROM receipts r
            JOIN household_members hm ON r.household_id = hm.household_id
            WHERE r.id = %s AND hm.user_id = %s AND hm.is_active = TRUE;
        """, (receipt_id, user_id))
        
        receipt_info = cur.fetchone()
        if not receipt_info:
            raise HTTPException(status_code=403, detail="Access denied: You are not a member of the household this receipt belongs to")

        payee_id = receipt_info['payee']

        # 2. Calculate sum of shares per user directly from 'amount' column
        cur.execute("""
            SELECT 
                io.user_id,
                SUM(io.amount) as total_share,
                CASE 
                    WHEN 'unsettled' = ANY(ARRAY_AGG(io.settled)) THEN 'unsettled'
                    WHEN 'pending' = ANY(ARRAY_AGG(io.settled)) THEN 'pending'
                    ELSE 'settled'
                END as status
            FROM receipt_items ri
            JOIN item_owners io ON ri.id = io.receipt_item_id
            WHERE ri.receipt_id = %s
            GROUP BY io.user_id;
        """, (receipt_id,))
        
        shares = cur.fetchall()
        
        payee_share = 0
        debtors = []
        
        for s in shares:
            u_id = s['user_id']
            u_share = float(s['total_share'])
            u_status = s['status']
            
            if u_id == payee_id:
                payee_share = u_share
            else:
                debtors.append({
                    "debtor": u_id,
                    "debtor_share": u_share,
                    "status": u_status
                })

        return {
            "payee": payee_id,
            "payee_share": payee_share,
            "debtors": debtors
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error calculating debts for receipt {receipt_id}: {e}")
        raise HTTPException(status_code=500, detail="Database error")
    finally:
        if conn:
            cur.close()
            conn.close()

@router.put("/{receipt_id}/items/{receipt_item_id}")
def update_receipt_item(
    receipt_id: UUID,
    receipt_item_id: UUID,
    payload: ReceiptItemUpdate,
    user_id: str = Depends(get_current_user_id)
):
    """
    Updates a specific receipt item's details.
    Only the payee who is a member of the household can modify it.
    If quantity or price changes, the item ownership is reset to the payee.
    """
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # 1. Verify receipt and payee
        cur.execute("SELECT payee, household_id FROM receipts WHERE id = %s", (receipt_id,))
        receipt = cur.fetchone()
        if not receipt:
            raise HTTPException(status_code=404, detail="Receipt not found")
        if receipt['payee'] != user_id:
            raise HTTPException(status_code=403, detail="Access denied: Only the payee can modify receipt items")

        # 1.5 Strict Lock: Verify if any existing owners are already 'pending' or 'settled'
        cur.execute("SELECT 1 FROM item_owners WHERE receipt_item_id = %s AND settled != 'unsettled'", (receipt_item_id,))
        if cur.fetchone():
            raise HTTPException(status_code=403, detail="Strict Lock: This item cannot be modified as a settlement has already been initiated or completed.")

        # 2. Verify membership
        cur.execute("SELECT 1 FROM household_members WHERE household_id = %s AND user_id = %s AND is_active = TRUE", (receipt['household_id'], user_id))
        if not cur.fetchone():
            raise HTTPException(status_code=403, detail="Access denied: You are no longer a member of this household")

        # 3. Get existing item info
        cur.execute("SELECT item_id, quantity, price_paid FROM receipt_items WHERE id = %s AND receipt_id = %s", (receipt_item_id, receipt_id))
        ri = cur.fetchone()
        if not ri:
            raise HTTPException(status_code=404, detail="Receipt item not found")

        item_id = ri['item_id']
        old_total = round(float(ri['quantity']) * float(ri['price_paid']), 2)

        # 4. Update items catalog (name, size)
        if payload.name is not None or payload.size is not None:
            updates = []
            params = []
            if payload.name is not None:
                updates.append("name = %s")
                params.append(payload.name)
            if payload.size is not None:
                updates.append("size = %s")
                params.append(payload.size)
            
            if updates:
                params.append(item_id)
                cur.execute(f"UPDATE items SET {', '.join(updates)} WHERE id = %s", tuple(params))

        # 5. Update receipt_items (quantity, price_paid)
        new_quantity = payload.quantity if payload.quantity is not None else float(ri['quantity'])
        new_price_paid = payload.price_paid if payload.price_paid is not None else float(ri['price_paid'])
        new_total = round(new_quantity * new_price_paid, 2)

        if payload.quantity is not None or payload.price_paid is not None:
            cur.execute("""
                UPDATE receipt_items 
                SET quantity = %s, price_paid = %s 
                WHERE id = %s
            """, (new_quantity, new_price_paid, receipt_item_id))

        # 6. Handle ownership reset if total changed
        if abs(new_total - old_total) > 0.01:
            cur.execute("DELETE FROM item_owners WHERE receipt_item_id = %s", (receipt_item_id,))
            cur.execute("""
                INSERT INTO item_owners (receipt_item_id, user_id, amount)
                VALUES (%s, %s, %s)
            """, (receipt_item_id, user_id, new_total))
        elif payload.quantity is not None or payload.price_paid is not None:
            # Even if total didn't change (rare but possible), update the payee's share if they are the only owner
            cur.execute("SELECT COUNT(*) as count FROM item_owners WHERE receipt_item_id = %s", (receipt_item_id,))
            if cur.fetchone()['count'] == 1:
                cur.execute("UPDATE item_owners SET amount = %s WHERE receipt_item_id = %s", (new_total, receipt_item_id))

        # Keep receipts.total immutable as the original scanned total so editing
        # misparsed item prices/quantities resolves the scanned-vs-items mismatch.
        conn.commit()
        return {"status": "success", "message": "Receipt item updated successfully"}

    except HTTPException:
        if conn: conn.rollback()
        raise
    except Exception as e:
        if conn: conn.rollback()
        logger.error(f"Error updating receipt item {receipt_item_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
    finally:
        if conn:
            cur.close()
            conn.close()

@router.patch("/{receipt_id}/settle")
def mark_receipt_as_pending(
    receipt_id: UUID,
    user_id: str = Depends(get_current_user_id)
):
    """
    Marks the current user's shares in a receipt as 'pending'.
    """
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor()
        
        cur.execute("""
            UPDATE item_owners io
            SET settled = 'pending'
            FROM receipt_items ri
            WHERE io.receipt_item_id = ri.id
              AND ri.receipt_id = %s
              AND io.user_id = %s
              AND io.settled = 'unsettled'
            RETURNING io.id;
        """, (receipt_id, user_id))
        
        if not cur.fetchall():
            raise HTTPException(status_code=404, detail="No unsettled shares found for this user in this receipt")
            
        conn.commit()
        return {"status": "success", "message": "Shares marked as pending"}
    except HTTPException:
        raise
    except Exception as e:
        if conn: conn.rollback()
        logger.error(f"Error marking receipt {receipt_id} as pending for user {user_id}: {e}")
        raise HTTPException(status_code=500, detail="Database error")
    finally:
        if conn:
            cur.close()
            conn.close()

@router.patch("/{receipt_id}/settle-confirm/{target_user_id}")
def confirm_receipt_settlement(
    receipt_id: UUID,
    target_user_id: str,
    user_id: str = Depends(get_current_user_id)
):
    """
    Confirms a user's shares in a receipt as 'settled'.
    Only the payee of the receipt can do this.
    """
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor()
        
        # 1. Verify user is payee
        cur.execute("SELECT payee FROM receipts WHERE id = %s", (receipt_id,))
        receipt = cur.fetchone()
        if not receipt:
            raise HTTPException(status_code=404, detail="Receipt not found")
        if receipt[0] != user_id:
            raise HTTPException(status_code=403, detail="Only the payee can confirm settlement")
            
        # 2. Update target user's shares to 'settled'
        cur.execute("""
            UPDATE item_owners io
            SET settled = 'settled'
            FROM receipt_items ri
            WHERE io.receipt_item_id = ri.id
              AND ri.receipt_id = %s
              AND io.user_id = %s
              AND io.settled != 'settled'
            RETURNING io.id;
        """, (receipt_id, target_user_id))
        
        if not cur.fetchall():
            raise HTTPException(status_code=404, detail="No unsettled or pending shares found for this user in this receipt")
            
        conn.commit()
        return {"status": "success", "message": "Shares marked as settled"}
    except HTTPException:
        raise
    except Exception as e:
        if conn: conn.rollback()
        logger.error(f"Error confirming settlement for receipt {receipt_id}, user {target_user_id}: {e}")
        raise HTTPException(status_code=500, detail="Database error")
    finally:
        if conn:
            cur.close()
            conn.close()

@router.delete("/{receipt_id}")
def delete_receipt(
    receipt_id: UUID,
    user_id: str = Depends(get_current_user_id)
):
    """
    Deletes a specific receipt and its associated items/owners.
    Only the payee who is still a member of the household can delete it.
    """
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        
        # 1. Fetch receipt to check payee and household_id
        cur.execute("SELECT payee, household_id FROM receipts WHERE id = %s", (receipt_id,))
        receipt = cur.fetchone()
        
        if not receipt:
            raise HTTPException(status_code=404, detail="Receipt not found")
            
        if receipt['payee'] != user_id:
            raise HTTPException(status_code=403, detail="Access denied: Only the payee can delete this receipt")

        # 2. Verify membership in the household
        cur.execute("SELECT 1 FROM household_members WHERE household_id = %s AND user_id = %s AND is_active = TRUE", (receipt['household_id'], user_id))
        if not cur.fetchone():
            raise HTTPException(status_code=403, detail="Access denied: You are no longer a member of this household")

        # 3. Delete associated records
        # item_owners -> receipt_items -> receipts
        cur.execute("SELECT id FROM receipt_items WHERE receipt_id = %s", (receipt_id,))
        ri_ids = [row['id'] for row in cur.fetchall()]
        
        if ri_ids:
            cur.execute("DELETE FROM item_owners WHERE receipt_item_id = ANY(%s::uuid[])", (ri_ids,))
            cur.execute("DELETE FROM receipt_items WHERE receipt_id = %s", (receipt_id,))
            
        cur.execute("DELETE FROM receipts WHERE id = %s", (receipt_id,))
        
        conn.commit()
        return {"status": "success", "message": "Receipt deleted successfully"}

    except HTTPException:
        if conn: conn.rollback()
        raise
    except Exception as e:
        if conn: conn.rollback()
        logger.error(f"Error deleting receipt {receipt_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
    finally:
        if conn:
            cur.close()
            conn.close()

