import random, pandas as pd, numpy as np
from datetime import date, timedelta
random.seed(26); np.random.seed(26)
vendors = [  # (gstin, name, interstate?)
 ("24AABCS1234A1Z5","Shree Traders",0),("24AACCP2345B1Z4","Patel Electricals",0),
 ("24AADCA3456C1Z3","Ahmedabad Steel Works",0),("24AAFCG4567D1Z2","Gujarat Packaging",0),
 ("24AAGCR5678E1Z1","Rajkot Components",0),("24AAHCS6789F1Z0","Sunrise Office Supplies",0),
 ("24AAICM7890G1Z9","Metro Industrial Solutions",0),("24AAJCP8901H1Z8","Prime Hardware",0),
 ("27AAKCB1122L1Z3","Bharat Chemicals Mumbai",1),("27AALCP3344M1Z9","Pune Precision Tools",1),
 ("08AAMCJ5566N1Z2","Jaipur Textiles",1),("33AANCT7788P1Z6","Chennai Auto Parts",1),
 ("24AAOCV9900Q1Z4","Vadodara Polymers",0),("24AAPCS2468R1Z8","Surat Synthetics",0),
 ("29AAQCB1357S1Z5","Bengaluru Tech Systems",1),
]
rates=[5,12,18,28]; rows=[]
for i in range(1,101):
    g,n,inter = vendors[(i*7)%len(vendors)]
    tv=round(random.uniform(4000,95000),2); r=random.choice(rates); tax=round(tv*r/100,2)
    igst = tax if inter else 0; cgst = 0 if inter else round(tax/2,2); sgst = cgst
    rows.append({"GSTIN":g,"Vendor Name":n,"Invoice Number":f"{n.split()[0][:3].upper()}/25-26/{100+i:04d}",
      "Invoice Date":(date(2026,8,1)+timedelta(days=random.randint(0,30))).isoformat(),"Document Type":"Invoice",
      "Taxable Value":tv,"Tax Rate (%)":r,"IGST":igst,"CGST":cgst,"SGST":sgst,"Total GST":round(igst+cgst+sgst,2),
      "Invoice Value":round(tv+igst+cgst+sgst,2),"Place of Supply":"Gujarat","Return Period":"August 2026"})
g2b=pd.DataFrame(rows)
# Purchase register: different headers, no total-GST column (engine must sum IGST+CGST+SGST), DD/MM/YYYY dates
pr=pd.DataFrame({"GSTIN of Supplier":g2b["GSTIN"],"Party Name":g2b["Vendor Name"],"Invoice No.":g2b["Invoice Number"],
  "Document Date":pd.to_datetime(g2b["Invoice Date"]).dt.strftime("%d/%m/%Y"),"Taxable Amount":g2b["Taxable Value"],
  "Integrated Tax":g2b["IGST"],"Central Tax":g2b["CGST"],"State Tax":g2b["SGST"],"Bill Amount":g2b["Invoice Value"]})
key=[]
def ix(inv): return pr.index[pr["Invoice No."]==inv][0]
def inv(i): return g2b.loc[i-1,"Invoice Number"]
def note(i,s,w): key.append({"Invoice (2B)":inv(i) if isinstance(i,int) else i,"Vendor":g2b.loc[i-1,"Vendor Name"] if isinstance(i,int) else "","Expected Status":s,"What was changed in the purchase register":w})
def bump_tax(i,delta):
    k=ix(inv(i)); col="Integrated Tax" if pr.loc[k,"Integrated Tax"]>0 else "Central Tax"
    if col=="Central Tax": pr.loc[k,"Central Tax"]=round(pr.loc[k,"Central Tax"]+delta/2,2); pr.loc[k,"State Tax"]=round(pr.loc[k,"State Tax"]+delta/2,2)
    else: pr.loc[k,col]=round(pr.loc[k,col]+delta,2)
# cosmetic -> Matched
pr.loc[ix(inv(4)),"Invoice No."]=inv(4).lower().replace("/","-"); note(4,"Matched","Invoice no in lowercase with hyphens")
pr.loc[ix(inv(9)),"Party Name"]=g2b.loc[8,"Vendor Name"]+" Pvt Ltd"; note(9,"Matched","Vendor name with 'Pvt Ltd'")
bump_tax(15,0.60); note(15,"Matched","GST off by ₹0.60 (rounding)")
# GSTIN
for i,new,w in [(6,None,"GSTIN: two characters swapped"),(33,None,"GSTIN: wrong state code"),(71,None,"GSTIN: last character missing")]:
    k=ix(inv(i)); g=pr.loc[k,"GSTIN of Supplier"]
    new = g[:5]+g[6]+g[5]+g[7:] if "swapped" in w else ("19"+g[2:] if "state" in w else g[:-1])
    pr.loc[k,"GSTIN of Supplier"]=new; note(i,"Mismatched",w)
# Invoice number
for i,f,w in [(12,lambda s:s.replace("/0","/"),"Leading zero dropped"),(48,lambda s:s[:-2]+s[-1]+s[-2],"Last two digits swapped"),(87,lambda s:s.replace("25-26","24-25"),"Wrong financial year in invoice no")]:
    k=ix(inv(i)); pr.loc[k,"Invoice No."]=f(pr.loc[k,"Invoice No."]); note(i,"Mismatched",w)
# Date
for i,days,w in [(20,3,"Booked 3 days late"),(55,-10,"Booked 10 days early"),(91,30,"Booked in next month")]:
    k=ix(inv(i)); d=pd.to_datetime(pr.loc[k,"Document Date"],format="%d/%m/%Y")+pd.Timedelta(days=days); pr.loc[k,"Document Date"]=d.strftime("%d/%m/%Y"); note(i,"Mismatched",w)
# Amount
for i,dl,w in [(26,750,"GST ₹750 higher"),(40,-200,"GST ₹200 lower"),(62,None,"Wrong tax rate (GST doubled)"),(78,None,"GST not entered (zero)")]:
    k=ix(inv(i)); cur=g2b.loc[i-1,"Total GST"]
    if dl is None: dl = cur if "doubled" in w else -cur
    bump_tax(i,dl); note(i,"Mismatched",w)
# Multiple
k=ix(inv(30)); pr.loc[k,"Document Date"]="15/09/2026"; bump_tax(30,1000); note(30,"Multiple Mismatches","Date + GST amount wrong")
k=ix(inv(66)); pr.loc[k,"Invoice No."]=pr.loc[k,"Invoice No."].replace("/25-26/","/25-26/1")[:-1]; pr.loc[k,"Document Date"]="01/08/2026" if g2b.loc[65,"Invoice Date"]!="2026-08-01" else "02/08/2026"
note(66,"Multiple Mismatches","Invoice no typo + wrong date")
# Missing in books
drop=[inv(i) for i in (17,44,83,99)]
for i in (17,44,83,99): note(i,"Missing in Purchase Register","Not booked in purchase register")
pr=pr[~pr["Invoice No."].isin(drop)]
# Extra in books (missing in 2B)
extra=pd.DataFrame([
 {"GSTIN of Supplier":"24AARCK4455T1Z7","Party Name":"Kutch Logistics","Invoice No.":"KL/25-26/0311","Document Date":"12/08/2026","Taxable Amount":32000,"Integrated Tax":0,"Central Tax":2880,"State Tax":2880,"Bill Amount":37760},
 {"GSTIN of Supplier":"27AAKCB1122L1Z3","Party Name":"Bharat Chemicals Mumbai","Invoice No.":"BHA/25-26/0250","Document Date":"28/08/2026","Taxable Amount":18000,"Integrated Tax":3240,"Central Tax":0,"State Tax":0,"Bill Amount":21240},
 {"GSTIN of Supplier":"24AASCN6677U1Z1","Party Name":"Navsari Fabricators","Invoice No.":"NF-2026-77","Document Date":"30/08/2026","Taxable Amount":9500,"Integrated Tax":0,"Central Tax":237.5,"State Tax":237.5,"Bill Amount":9975},
])
for e in extra["Invoice No."]: key.append({"Invoice (2B)":e,"Vendor":extra.loc[extra["Invoice No."]==e,"Party Name"].iloc[0],"Expected Status":"Missing in GSTR-2B","What was changed in the purchase register":"Extra bill booked, supplier hasn't reported it"})
dups=pr[pr["Invoice No."].isin([inv(37),inv(58)])]
for i in (37,58): note(i,"Matched + Duplicate in Purchase Register","Same bill booked twice")
pr=pd.concat([pr,extra,dups],ignore_index=True)
g2b.to_excel("GSTR_2B_August_2026.xlsx",index=False,sheet_name="GSTR-2B")
pr.to_excel("Purchase_Register_August_2026.xlsx",index=False,sheet_name="Purchase Register")
pd.DataFrame(key).to_excel("Answer_Key_August_2026.xlsx",index=False,sheet_name="Answer Key")
print(len(g2b),len(pr),len(key))
