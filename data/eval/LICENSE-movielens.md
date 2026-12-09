# MovieLens terms for `reco-cases.json`

`reco-cases.json` in this directory is a transformation of the MovieLens ml-32m data set (GroupLens, University
of Minnesota): 6,000 title pairs ranked by normalised pointwise mutual information of their co-ratings
(`tools/rulers/movielens_pairs.py`). It is the recommendation ruler that `tools/rulers/score_reco.py` scores
ranking changes against.

It is **not** part of any release. The store, its manifest and the corpus bundle are built from other inputs, and
`pipeline/build_store_test.py` fails if the store writer or the publisher ever names this file. It is licensed to
you under the terms below and not under the repository's MIT licence.

## Usage licence

The terms are those of the ml-32m README (https://grouplens.org/datasets/movielens/), which cover the data set
and transformations of it:

- Neither the University of Minnesota nor any of the researchers involved can guarantee the correctness of the
  data, its suitability for any particular purpose, or the validity of results based on the use of the data set.
- The data set may be used for any research purposes under the following conditions:
  - The user may not state or imply any endorsement from the University of Minnesota or the GroupLens Research
    Group.
  - The user must acknowledge the use of the data set in publications resulting from the use of the data set
    (see the citation below).
  - The user may redistribute the data set, including transformations, so long as it is distributed under these
    same license conditions.
  - The user may not use this information for any commercial or revenue-bearing purposes without first obtaining
    permission from a faculty member of the GroupLens Research Project at the University of Minnesota.
- The executable software scripts are provided "as is" without warranty of any kind, either expressed or
  implied, including, but not limited to, the implied warranties of merchantability and fitness for a particular
  purpose. The entire risk as to the quality and performance of them is with you.

## Citation

F. Maxwell Harper and Joseph A. Konstan. 2015. The MovieLens Datasets: History and Context. ACM Transactions on
Interactive Intelligent Systems (TiiS) 5, 4: 19:1-19:19. https://doi.org/10.1145/2827872

Questions about the terms: grouplens-info@umn.edu
