import psycopg2


def get_data(number):
    conn = psycopg2.connect(
        database="literev",
        host="172.22.0.2",
        user="literev",
        password="literevqsx3409po",
        port="35432",
    )
    cursor = conn.cursor()
    cursor.execute(
        f"SELECT id, raw_document_id, preprocessed_document FROM public.literev_document WHERE project_id = {number}"
    )
    # print(cursor.fetchone())

    # data = cursor.fetchmany(size=len_data)
    data = cursor.fetchall()  # cursor.fetchall()
    conn.close()

    # print(data[0])
    print("------------------------------")
    # print(data[-1])
    # print(len(data))
    return data
