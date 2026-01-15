import pandas as pd

# CONFIG 
INPUT_CSV = 'paris_access_points.csv'
OUTPUT_CSV = 'paris_access_points.csv'
# DATE_COLUMN = 'Dernière détection'  # coluna de data
# MIN_YEAR = 2020                     # manter apenas linhas a partir desse ano

# lê arquivo
df = pd.read_csv(INPUT_CSV)

# converte coluna de data
# df[DATE_COLUMN] = pd.to_datetime(df[DATE_COLUMN], errors='coerce')

# filtra pelo ano
# df_filtrado = df[df[DATE_COLUMN].dt.year >= MIN_YEAR].reset_index(drop=True)

# remove colunas que não queremos
# COLS_TO_DROP = ['Dernière détection']
# df_filtrado = df.drop(columns=COLS_TO_DROP, errors='ignore')

# --- reordenar colunas: MAC antes de RSSI ---
# cols = list(df.columns)

# mac_col = "MAC"
# rssi_col = "SSID"

# if mac_col in cols and rssi_col in cols:
#     i_mac = cols.index(mac_col)
#     i_rssi = cols.index(rssi_col)
#     # troca as posições
#     cols[i_mac], cols[i_rssi] = cols[i_rssi], cols[i_mac]
#     df_filtrado = df[cols]

# --- remover linhas repetidas (todas as colunas iguais) ---
df_filtrado = df.drop_duplicates().reset_index(drop=True)

# salva resultado
df_filtrado.to_csv(OUTPUT_CSV, index=False)

print(f"Filtered file saved as '{OUTPUT_CSV}' with {len(df_filtrado)} rows.")
