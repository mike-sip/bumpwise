import pandas as pd


def load(path):
    df = pd.read_csv(path, squeeze=True)  # BREAK squeeze removed
    df = df.append({"a": 2}, ignore_index=True)  # BREAK DataFrame.append removed, use pd.concat
    for name, column in df.iteritems():  # BREAK DataFrame.iteritems removed, use items
        print(name, column)
    index = pd.Int64Index([1, 2])  # BREAK Int64Index removed, use pd.Index
    df.to_csv("out.csv", line_terminator="\n")  # BREAK line_terminator renamed lineterminator
    merged = pd.concat([df, df])
    return merged, index
