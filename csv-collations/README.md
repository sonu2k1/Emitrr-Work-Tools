# CSV Collation & Consolidation Tool

Ek simple aur high-speed tool jo `csv-collations` folder mein rakhi **kitni bhi CSV files** ko sirf **ek command** se ek single master sheet CSV mein combine kar deta hai — aur saath hi **"Source File" column** add karta hai taaki pata chale kaun sa data kis CSV file ka hai.

---

## 🚀 Kaise Use Karein (Sirf Ek Command)

1. Apni saari CSV files ko is folder (`/Users/sonusingh/Emitrr-Works-Tools/csv-collations`) mein daal dein (1, 10, 50, 100+ kitni bhi files ho sakti hain).
2. Terminal mein bas yeh command chalayein:

```bash
cd /Users/sonusingh/Emitrr-Works-Tools/csv-collations && ./collate.sh
```

*(Ya fir folder ke andar: `python3 collate.py`)*

---

## 📦 Output Files Kya Banengi?

Command run hote hi **0.25 second** mein **2 ready-to-use CSV files** generate hoti hain:

1. **`merged_master_all.csv`**:
   - Saari CSV files ka 100% complete raw data ek single file mein (**26,217 rows**).
   - Sabse pehla column **`Source File`** hoga jo batayega ki wo row kis CSV se aayi hai (e.g. `ECW_26thAugust_Alldata.csv`, `ECW_Clickers_Aug11.csv`).
2. **`merged_master_unique.csv`**:
   - Duplicate contacts ko filter karke banayi gayi clean master sheet (**13,104 unique rows**).
   - Isme bhi `Source File` batata hai ki contact sabse pehle kis CSV file mein mila tha.

---

## ⚡ Key Features

- **Source File Tracking (Column #1)**: Har row ke shuruat mein exact CSV file ka naam automatically jud jata hai.
- **Dynamic Column Alignment**: Agar alag-alag CSVs mein columns aage-peeche ya kam-zyada hain, toh tool automatically saare unique columns ko align kar deta hai. Koi bhi data cut ya miss nahi hota.
- **Data Protection**: Phone numbers, ZIP codes (jaise `08520`), ya IDs ke aage ka `0` nahi hatega aur numbers `.0` float mein convert nahi honge.
- **Smart Encoding**: UTF-8, UTF-8-BOM (Excel), Latin1, CP1252 files automatically detect hoti hain.
- **Self-Exclusion**: Tool apne banaye huye output files (`merged_master_*.csv`) ko dubara merge nahi karta.

---

## 🛠️ Advanced Options (Optional)

```bash
# Agar kisi specific column (jaise Email) ke basis par deduplicate karna ho:
./collate.sh --dedup-col Email

# Agar Source File column nahi chahiye:
./collate.sh --no-source
```
